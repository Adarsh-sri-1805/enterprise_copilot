"""CrewAI Flow orchestration and scoped diagnostic tools."""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from typing import ClassVar

from pydantic import Field
from sqlalchemy import select

from backend.agent_schemas import DiagnosticPlan, Intake, InvestigationOutput, ResolutionOutput
from backend.agent_telemetry import run_check
from backend.config import settings
from backend.crew_tasks import RESOLUTION, reason
from backend.db import Evidence, Session
from backend.provider import configured_targets, crewai_llm, metric
from backend.support import answer, passages
from backend.ticket_draft import begin_clarification, continue_clarification, draft_ticket
from backend.workflow import collect

CHECKS = {
    "client": "check_vpn_client_version", "network": "check_network_stability",
    "dns": "check_dns_resolution", "authentication": "check_authentication_status",
    "configuration": "check_vpn_configuration", "session": "check_session_timeout",
    "gateway": "check_gateway_availability", "connection": "check_connection_status",
    "firewall": "check_recorded_firewall_events",
}


class InvestigationPlan(InvestigationOutput, DiagnosticPlan):
    candidate_actions: list[str] = Field(default_factory=list, max_length=4)
    clarification: str = ""
    intake: Intake | None = None


class EvaluatedResolution(ResolutionOutput):
    likely_issue: str
    viable_causes: list[str] = Field(default_factory=list, max_length=4)
    solution_comparisons: list[dict[str,str]] = Field(default_factory=list,max_length=4)


def execute_flow(run, mode):
    from crewai.flow.flow import Flow, listen, router, start
    from crewai.tools import tool

    with Session() as db:
        cfg = settings(db)
    deadline = time.monotonic() + 80
    llm = crewai_llm(run.provider, run.model, targets=configured_targets(cfg),
                     deadline=deadline, cancelled=run.check_cancelled)

    def recommend(context, instruction):
        run.stage("resolution", "Preparing a solution")
        result = reason(llm, RESOLUTION, instruction + " Compare supported actions by evidence, device compatibility, "
                        "policy, disruption, reversibility and effort. Explain the likely issue and recommend one "
                        "practical solution. Compare at least two when supported in solution_comparisons, with action, evidence, compatibility, risk and reversibility. Treat operator observations as reported evidence. Never claim a server-side cause is confirmed without independent telemetry. Apply protocol-specific advice only if the protocol is known. For demos select simulation_actions matching the recommended steps.",
                        EvaluatedResolution, context)
        result["reason"] = result["likely_issue"] + "\n\n" + result["reason"]
        disposition = run.save_recommendation(result)
        if disposition == "escalate":
            escalation_tool(run, result["reason"], result["next_steps"]).run()
        elif disposition == "request_logs":
            draft_ticket(run, llm, "needs_logs")

    def investigate():
        run.stage("retrieval", "Checking available information")
        started = time.monotonic()
        with Session.begin() as db:
            _, ids = collect(db, run.incident(db), register=False)
        run.use_evidence(ids)
        metric("incident_retrieval", started)
        run.stage("investigation", "Investigating the issue")
        context = run.context()
        result = reason(llm, RESOLUTION, "Generate several plausible causes and candidate actions. Select at most "
                        "four checks from the schema, only when applicable to stored incident evidence. Ask for clarification "
                        "only when an essential detail is missing. Include intake details for a newly reported issue. Cite only supplied evidence IDs.",
                        InvestigationPlan, context)
        if result["intake"]:
            run.record_intake(result["intake"])
        run.save_hypotheses(result, "initial")
        if result["clarification"] and not context["attached_logs"]:
            begin_clarification(run, llm, result["clarification"])
            return None
        return result

    def evaluate_plan(plan):
        def diagnostic(name):
            def invoke() -> str:
                run.check_cancelled()
                started = time.monotonic()
                with Session() as db:
                    evidence = db.scalars(select(Evidence).where(Evidence.id.in_(run.evidence_ids))).all()
                    result = run_check(db, run.incident(db), name, evidence)
                metric("tool", started, tool=CHECKS[name], result=result["result"])
                return json.dumps(result)
            invoke.__doc__ = "Analyze stored incident evidence. The tool does not contact infrastructure."
            return tool(CHECKS[name])(invoke)

        tools = [diagnostic(name) for name in dict.fromkeys(plan["checks"])]
        if tools:
            run.stage("diagnostic", "Checking the evidence")
            with ThreadPoolExecutor(max_workers=min(4, len(tools))) as pool:
                for result in pool.map(lambda check: json.loads(check.run()), tools):
                    run.save_diagnostic(result)
        context = run.context(include_results=True)
        context["candidate_actions"] = plan["candidate_actions"]
        context["hypotheses"] = [row for row in context["hypotheses"] if row["supporting_evidence"]]
        recommend(context, "Reassess causes against the recorded checks. Reject unsupported or contradicted "
                  "candidates. Recommend the best-supported next action, request logs, or escalate.")

    class IncidentFlow(Flow):
        _skip_auto_memory: ClassVar[bool] = True

        @start()
        def begin(self):
            run.check_cancelled()
            return mode

        @router(begin)
        def route_mode(self, selected):
            return selected

        @listen("question")
        def chat(self):
            run.stage("resolution", "Checking available information")
            context = run.context(include_results=True)
            question = context["conversation"][-1]["body"]
            with Session() as db:
                sources = passages(db, question)
            run.stage("support", "Creating a response")
            follow_up = {
                "history": context["conversation"][-5:-1],
                "summary": context.get("summary"),
                "recommendation": (context.get("proposal") or {}).get("recommendation"),
                "verification": (context.get("verification") or {}).get("detail"),
                "diagnostics": context["diagnostics"][-4:],
            }
            text, used = answer(cfg, question, follow_up, sources, deadline, run.check_cancelled)
            if used:
                references = {}
                for item in used:
                    identifier = item["id"].split(" ? ",1)[0].removeprefix("DOC-")
                    if identifier.isdigit():
                        references[identifier] = item["title"].replace("[","").replace("]","")
                if references:
                    text += "\n\nSources:\n" + "\n".join(
                        f"- [{title}](/api/documents/{int(identifier)})" for identifier,title in references.items())
            run.reply(text)

        @listen("alternative")
        def alternative_solution(self):
            recommend(run.context(include_results=True), "Find an alternative using the existing findings and failed action. Do not repeat a failed or rejected action.")

        @listen("investigate")
        def plan(self):
            return investigate()

        @listen(plan)
        def evaluate(self, plan):
            if plan is not None:
                evaluate_plan(plan)

        @listen("clarify")
        def apply_answer(self):
            # The operator answered a clarification question: update the draft, then either ask the next
            # question or, when enough is known, continue with the normal investigation in the same run.
            if continue_clarification(run, llm) == "resume":
                result = investigate()
                if result is not None:
                    evaluate_plan(result)

    IncidentFlow(tracing=False, suppress_flow_events=True).kickoff()


def escalation_tool(run, reason_text, next_steps=()):
    from crewai.tools import tool

    @tool("create_support_ticket")
    def create_support_ticket() -> str:
        """Create or reuse one local support ticket for this incident."""
        return json.dumps(run.escalate(reason_text, next_steps))

    return create_support_ticket


def execute_guarded_action(run, mode):
    from crewai.flow.flow import Flow, start
    from crewai.tools import tool

    @tool("verify_connection_recovery")
    def verify_connection_recovery() -> str:
        """Evaluate recorded telemetry after approved remediation."""
        return json.dumps(run.verify())

    class ActionFlow(Flow):
        _skip_auto_memory: ClassVar[bool] = True

        @start()
        def action(self):
            if mode == "verify":
                run.stage("resolution", "Verifying recovery")
                return verify_connection_recovery.run()
            return escalation_tool(run, "Operator requested support escalation.").run()

    ActionFlow(tracing=False, suppress_flow_events=True).kickoff()

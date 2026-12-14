import type { Evidence,Output } from '../types'
import type { Proposal,Run,Stage,TicketDraft } from '../investigation'
import { Badge,Card,State } from './ui'

export function citations(value:unknown,evidence:Evidence[]) {
  const valid=new Set(evidence.map(item=>item.id))
  return Array.isArray(value)?value.filter((id):id is string=>typeof id==='string'&&valid.has(id)):[]
}

export function Citations({ids,evidence}:{ids:unknown;evidence:Evidence[]}) {
  const list=citations(ids,evidence)
  if(!list.length)return null
  return <div className="actions wrap citation-list">{list.map(id=>{
    const item=evidence.find(row=>row.id===id)!
    return <a className="text-link mono" href={'#'+id} key={id} onClick={event=>{
      event.preventDefault()
      const target=document.getElementById(id)
      if(target instanceof HTMLDetailsElement)target.open=true
      target?.scrollIntoView({block:'center'})
      target?.querySelector('summary')?.focus({preventScroll:true})
    }}>{item.source}</a>
  })}</div>
}

export function Timeline({items}:{items:Stage[]}) {
  if(!items.length)return <State text="No investigation stages recorded."/>
  return <ol className="timeline">{[...items].reverse().map(item=><li key={item.id}><span className="timeline-dot"/>
    <div><strong>{item.label}</strong><small>{item.agent} · {new Date(item.created).toLocaleString()}</small>
    {item.detail&&<p className="muted">{item.detail}</p>}</div></li>)}</ol>
}

const list=(value:unknown)=>Array.isArray(value)?value.filter((item):item is string=>typeof item==='string'):[]
const line=(value:unknown)=>typeof value==='string'?value:''

export function Findings({hypotheses,diagnostics,evidence}:{hypotheses:Output[];diagnostics:Output[];evidence:Evidence[]}) {
  const batch=hypotheses.at(-1)?.payload.batch
  const ranked=hypotheses.filter(item=>item.payload.batch===batch)
  return <div className="grid-pair">
    <Card title="Root-cause hypotheses">{ranked.length?ranked.map(({id,payload:p})=><article className="result finding" key={id}>
      <div className="section-head"><h3>{String(p.rank)}. {line(p.cause)}</h3><Badge>{line(p.confidence)||'Low'}</Badge></div>
      <p>{line(p.explanation)}</p><small className="muted">Supporting evidence</small><Citations ids={p.supporting_evidence} evidence={evidence}/>
      {citations(p.contradictory_evidence,evidence).length>0&&<><small className="muted">Contradictory evidence</small><Citations ids={p.contradictory_evidence} evidence={evidence}/></>}
      {!!list(p.checks).length&&<p className="muted">Suggested checks · {list(p.checks).join(', ')}</p>}
    </article>):<State text="No hypotheses recorded."/>}</Card>
    <Card title="Diagnostic results">{diagnostics.length?[...diagnostics].reverse().map(({id,payload:p})=><article className="result finding" key={id}>
      <div className="section-head"><h3>{line(p.check)}</h3><Badge>{line(p.result)||'Inconclusive'}</Badge></div>
      {p.simulated===true&&<small className="muted">Simulated diagnostic</small>}<p>{line(p.detail)}</p><Citations ids={p.evidence_ids} evidence={evidence}/>
    </article>):<State text="No diagnostic results recorded."/>}</Card>
  </div>
}

export function Recommendation({proposal,evidence,run}:{proposal:Proposal;evidence:Evidence[];run:Run}) {
  return <div className="result-list">
    <p><strong>{proposal.recommendation}</strong></p><p>{proposal.reason}</p>
    {!!proposal.prerequisites.length&&<p className="muted">Prerequisites · {proposal.prerequisites.join(', ')}</p>}
    {!!proposal.steps.length&&<ol className="resolution-steps">{proposal.steps.map((step,i)=><li key={i}>{step}</li>)}</ol>}
    {proposal.expected_outcome&&<p><strong>Expected outcome</strong> · {proposal.expected_outcome}</p>}
    <Citations ids={proposal.supporting_evidence} evidence={evidence}/>
    {run.approval&&<p className="muted">Action recorded · {run.approval.kind==='simulated'?'Approved simulation':'Operator marked manual action complete'}</p>}
    {run.verification&&<article className="result"><strong>Recovery · {run.verification.result}</strong><p>{run.verification.detail}</p><Citations ids={run.verification.evidence_ids} evidence={evidence}/></article>}
  </div>
}

function DraftList({label,items,empty}:{label:string;items?:string[];empty:string}) {
  return <div><strong>{label}</strong>{items?.length?<ul className="resolution-steps">{items.map((item,i)=><li key={i}>{item}</li>)}</ul>:<p className="muted">{empty}</p>}</div>
}

/** Ticket draft prepared when an investigation stops for lack of evidence. It is never submitted automatically. */
export function TicketDraftView({draft}:{draft:TicketDraft}) {
  if(draft.status==='failed')
    return <p className="muted" role="status">{draft.notice||'A ticket draft could not be prepared. The investigation result above is unchanged.'}</p>
  return <div className="result-list">
    {draft.source==='fallback'&&<p className="muted" role="status">{draft.notice}</p>}
    <p><strong>{draft.title}</strong></p>
    <div className="actions wrap"><Badge>Draft</Badge>{draft.priority&&<Badge>{draft.priority}</Badge>}{draft.category&&<Badge>{draft.category}</Badge>}</div>
    <p className="muted">Affected system · {draft.affected_system||'Unknown'} · Device · {draft.device||'Unknown'}</p>
    {draft.description&&<p>{draft.description}</p>}
    <DraftList label="Observed symptoms" items={draft.observed_symptoms} empty="None reported yet."/>
    <DraftList label="Available evidence" items={draft.available_evidence} empty="No evidence is recorded for this incident."/>
    <DraftList label="Missing information" items={draft.missing_information} empty="None listed."/>
    <DraftList label="Troubleshooting so far" items={draft.troubleshooting_attempts} empty="No troubleshooting is recorded."/>
    <DraftList label="Recommended next steps" items={draft.recommended_next_steps} empty="None listed."/>
  </div>
}

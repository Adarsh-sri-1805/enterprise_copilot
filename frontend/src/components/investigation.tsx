import type { Evidence,Output } from '../types'
import type { ReactNode } from 'react'
import type { Clarification,Proposal,Run,Stage,TicketDraft } from '../investigation'
import { Badge,Button,Card,State } from './ui'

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

const when=(value?:string)=>value?new Date(value).toLocaleString():''

function DraftField({name,label,changed,children}:{name:string;label:string;changed:string[];children:ReactNode}) {
  return <div className={changed.includes(name)?'draft-field recent':'draft-field'}><strong>{label}</strong>{children}</div>
}

function DraftList({name,label,items,empty,changed}:{name:string;label:string;items?:string[];empty:string;changed:string[]}) {
  return <DraftField name={name} label={label} changed={changed}>
    {items?.length?<ul className="resolution-steps">{items.map((item,i)=><li key={i}>{item}</li>)}</ul>:<p className="muted">{empty}</p>}
  </DraftField>
}

/** Focused clarification question with selectable answers. Typed answers use the reply box above. */
function ClarificationPrompt({clarification,disabled,answer}:{clarification:Clarification;disabled:boolean;answer:(extra:Record<string,unknown>)=>void}) {
  const pending=clarification.pending
  if(!pending)return null
  return <div className="clarify" role="group" aria-label="Clarification question">
    <p className="muted">Question {pending.round} of up to {clarification.max}</p>
    <p><strong>{pending.question}</strong></p>
    <div className="actions wrap">
      {pending.options.map(option=><Button key={option} variant="outline" disabled={disabled} onClick={()=>answer({body:option,reply:'option'})}>{option}</Button>)}
      {pending.field!=='logs'&&<Button variant="ghost" disabled={disabled} onClick={()=>answer({reply:'unknown'})}>I don&apos;t know</Button>}
      <Button variant="ghost" disabled={disabled} onClick={()=>answer({reply:'skip'})}>Skip question</Button>
    </div>
    <p className="muted">{pending.field==='device'?'Choose the device in “Associate device” below the reply box, or describe it there.':'Or type your own answer in the reply box.'}</p>
  </div>
}

/** Ticket draft prepared when an investigation stops for lack of evidence. It is never submitted automatically. */
export function TicketDraftView({draft,run,disabled=true,answer}:{draft:TicketDraft;run?:Run;disabled?:boolean;answer?:(extra:Record<string,unknown>)=>void}) {
  const updating=!!run?.busy&&run.retry_mode==='clarify'
  if(draft.status==='failed')
    return <p className="muted" role="status">{draft.notice||'A ticket draft could not be prepared. The investigation result above is unchanged.'}</p>
  const changed=draft.revision&&draft.revision>1?draft.changed??[]:[]
  const progress=draft.progress
  const body=<>
    <div className="actions wrap"><Badge>{draft.status==='not_required'?'No longer required':'Draft'}</Badge>{draft.priority&&<Badge>{draft.priority}</Badge>}{draft.category&&<Badge>{draft.category}</Badge>}</div>
    <DraftField name="title" label="Title" changed={changed}><p>{draft.title}</p></DraftField>
    <div className="draft-grid">
      <DraftField name="affected_system" label="Affected system" changed={changed}><p>{draft.affected_system||'Unknown'}</p></DraftField>
      <DraftField name="device" label="Device" changed={changed}><p>{draft.device||'Unknown'}</p></DraftField>
      {draft.started&&<DraftField name="started" label="Started" changed={changed}><p>{draft.started}</p></DraftField>}
    </div>
    {draft.description&&<DraftField name="description" label="Description" changed={changed}><p>{draft.description}</p></DraftField>}
    {!!draft.reported_errors?.length&&<DraftList name="reported_errors" label="Reported error messages" items={draft.reported_errors} empty="" changed={changed}/>}
    <DraftList name="observed_symptoms" label="Observed symptoms" items={draft.observed_symptoms} empty="None reported yet." changed={changed}/>
    <DraftList name="available_evidence" label="Available evidence" items={draft.available_evidence} empty="No evidence is recorded for this incident." changed={changed}/>
    <DraftList name="missing_information" label="Missing information" items={draft.missing_information} empty="Nothing listed as missing." changed={changed}/>
    <DraftList name="troubleshooting_attempts" label="Troubleshooting so far" items={draft.troubleshooting_attempts} empty="No troubleshooting is recorded." changed={changed}/>
    <DraftList name="recommended_next_steps" label="Recommended next steps" items={draft.recommended_next_steps} empty="None listed." changed={changed}/>
  </>
  return <div className="result-list">
    <p className="muted draft-meta">{draft.revision?`Revision ${draft.revision}`:'Draft'}{draft.updated?` · Updated ${when(draft.updated)}`:''}</p>
    {updating&&<p role="status" className="draft-updating">Updating the draft…</p>}
    {draft.notice&&<p className="muted" role="status">{draft.notice}</p>}
    {progress&&draft.status==='draft'&&<div className="draft-progress">
      <span className="muted">{progress.known} of {progress.total} key details confirmed{progress.answered>progress.known?` · ${progress.answered-progress.known} unknown or skipped`:''}</span>
      <div className="bar" role="progressbar" aria-valuemin={0} aria-valuemax={progress.total} aria-valuenow={progress.known}><i style={{width:`${(progress.known/progress.total)*100}%`}}/></div>
    </div>}
    {draft.status==='draft'&&run?.clarification&&answer&&<ClarificationPrompt clarification={run.clarification} disabled={disabled} answer={answer}/>}
    {draft.status==='not_required'?<details><summary>Show the saved draft</summary><div className="result-list">{body}</div></details>:body}
  </div>
}

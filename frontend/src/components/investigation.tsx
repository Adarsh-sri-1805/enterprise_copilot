import type { Evidence,Output } from '../types'
import type { Proposal,Run,Stage } from '../investigation'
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


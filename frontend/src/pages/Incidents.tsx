import { Recommendation } from '../components/investigation'
import { useState } from 'react'
import { Download, Plus, Search, Upload } from 'lucide-react'
import { api,apiUrl,openProtected,params } from '../api'
import { useAction,useQuery } from '../hooks'
import { Badge,Button,Card,Field,Heading,Modal,Select,State,Table,date,num,severities,statuses } from '../components/ui'
import type { Asset,Evidence,Incident,IncidentDetail } from '../types'

export type Notify=(message:string,error?:boolean)=>void

export function EvidenceList({items}:{items:Evidence[]}) {
  if(!items.length)return <State text="No evidence collected."/>
  return <div className="evidence-list">{items.map(item=><details id={item.id} key={item.id}>
    <summary><strong>{item.kind}</strong> {item.source}</summary>
    <small className="muted">{item.id} · {date(item.timestamp)}{['knowledge','historical'].includes(item.kind)?' · Similarity '+item.relevance.toFixed(3):''}</small>
        {typeof item.content.document_id==='number'&&<a className="text-link" href={apiUrl('/documents/'+item.content.document_id)} target="_blank" rel="noreferrer" onClick={event=>{event.preventDefault();void openProtected('/documents/'+item.content.document_id,{newTab:true})}}>Open source document</a>}
    <pre>{JSON.stringify(item.content,null,2)}</pre>
  </details>)}</div>
}

function EditIncident({item,close,saved,notify}:{item?:Incident;close:()=>void;saved:(id:number)=>void;notify:Notify}) {
  const assets=useQuery<Asset[]>('/assets')
  const action=useAction(notify)
  return <Modal title={item?'Edit incident':'New incident'} close={close}>
    <form className="form-grid" onSubmit={async e=>{
      e.preventDefault()
      const values=Object.fromEntries(new FormData(e.currentTarget))
      const stamp=String(values.occurred??'')
      const payload={...values,asset_id:values.asset_id||null,occurred:stamp?new Date(stamp).toISOString():null}
      const result=await action.run(()=>api<Incident>(item?'/incidents/'+item.id:'/incidents',item?'PUT':'POST',payload),'Incident saved')
      if(result)saved(result.id)
    }}>
      <Field label="Title"><input required maxLength={140} name="title" defaultValue={item?.title}/></Field>
      <Field label="Description"><textarea required name="description" rows={4} maxLength={4000} defaultValue={item?.description}/></Field>
      <div className="form-pair">
        <Field label="Category"><input name="category" required defaultValue={item?.category??'VPN'}/></Field>
        <Field label="Severity"><select name="severity" defaultValue={item?.severity??'Medium'}>{severities.map(x=><option key={x}>{x}</option>)}</select></Field>
        <Field label="Status"><select name="status" defaultValue={item?.status??'Open'}>{statuses.map(x=><option key={x}>{x}</option>)}</select></Field>
        <Field label="Device"><select name="asset_id" key={assets.data?'ready':'loading'} defaultValue={item?.asset_id??''}><option value="">Unassigned</option>{assets.data?.map(x=><option key={x.id} value={x.id}>{x.id} · {x.owner}</option>)}</select></Field>
      </div>
      <Field label="Incident time (local)"><input name="occurred" type="datetime-local" defaultValue={item?.occurred?new Date(new Date(item.occurred).getTime()-new Date(item.occurred).getTimezoneOffset()*60000).toISOString().slice(0,16):''}/></Field>
      {assets.error&&<State error={assets.error}/>}
      <footer className="actions end"><Button type="button" onClick={close}>Cancel</Button><Button variant="primary" disabled={action.busy||assets.loading}>{action.busy?'Saving…':'Save incident'}</Button></footer>
    </form>
  </Modal>
}

export function Incidents({route,go,notify}:{route:URLSearchParams;go:(path:string)=>void;notify:Notify}) {
  const [q,setQ]=useState(''),[status,setStatus]=useState(''),[severity,setSeverity]=useState('')
  const [edit,setEdit]=useState(false),[remove,setRemove]=useState(false)
  const id=route.get('id')
  const list=useQuery<Incident[]>('/incidents'+params({q,status,severity}))
  const detail=useQuery<IncidentDetail>(id?'/incidents/'+id:null)
  const action=useAction(notify)
  const item=detail.data
  return <><Heading title="Incidents" description="Track reported issues, affected devices and investigation history.">
    <Button variant="primary" onClick={()=>go('incidents?new=1')}><Plus size={17}/> New incident</Button>
  </Heading>
  <Card><div className="filters"><label className="search"><Search size={16}/><input aria-label="Search incidents" placeholder="Search incidents" value={q} onChange={e=>setQ(e.target.value)}/></label><Select placeholder="All statuses" items={statuses} value={status} onChange={setStatus}/><Select placeholder="All severities" items={severities} value={severity} onChange={setSeverity}/></div>
    {!list.data?<State loading={list.loading} error={list.error}/>:<Table headers={['Incident','Device','Category','Severity','Status','Created']} rows={list.data.map(x=>[
      <button className="text-link" onClick={()=>go('incidents?id='+x.id)}><span className="mono">{num(x.id)}</span> {x.title}</button>,x.asset_id??'—',x.category,<Badge>{x.severity}</Badge>,<Badge>{x.status}</Badge>,date(x.created)
    ])}/>}
  </Card>
  {id&&!edit&&!remove&&<Modal title={item?.title??'Incident details'} close={()=>go('incidents')}>
    {!item?<State loading={detail.loading} error={detail.error}/>:<div className="form-grid">
      <div className="actions"><span className="mono">{num(item.id)}</span><Badge>{item.status}</Badge><Badge>{item.severity}</Badge></div>
      <p>{item.description}</p><p className="muted">{item.asset?item.asset.id+' · '+item.asset.os+' · VPN '+item.asset.client:'No device assigned'}</p>
      <Card title="Log attachments" action={item.investigations[0]?.conversation_id&&<a className="text-link" href={'#copilot?id='+item.investigations[0].conversation_id}>Open investigation</a>}>
        <form className="actions wrap" onSubmit={async e=>{
          e.preventDefault()
          const form=new FormData(e.currentTarget)
          form.set('incident_id',String(item.id))
          if(await action.run(()=>api('/logs','POST',form),'Log attached'))detail.reload()
        }}><input aria-label="Select incident log" name="file" type="file" accept=".csv,.json,.txt,.log" required/>
          <Button disabled={action.busy}><Upload size={15}/> Attach log</Button></form>
        {item.logs.length?<ul className="plain-list">{item.logs.map(x=><li key={x.id}><span>{x.name}</span></li>)}</ul>:<State text="No files attached."/>}
      </Card>
      <Card title="Activity">{item.history.length?<ul className="plain-list">{item.history.map(x=><li key={x.id}>{x.event} <small className="muted">{date(x.created)}</small></li>)}</ul>:<State text="No activity recorded."/>}</Card>
            <Card title="Evidence"><EvidenceList items={item.evidence}/></Card>
      {item.investigations.map(run=><div className="side-stack" key={run.id}>
        <p className="muted">Support status · {run.state.replaceAll("_"," ")}</p>
        {run.proposal&&<Card title="Resolution"><Recommendation proposal={run.proposal} evidence={item.evidence} run={run}/></Card>}
        {!run.proposal&&run.verification&&<Card title="Recovery"><p>{run.verification.result==='user-confirmed'?'Operator-confirmed':run.verification.result}</p><p>{run.verification.detail}</p></Card>}
      </div>)}
      <div><a className="button button-outline" href={apiUrl('/incidents/'+item.id+'/report')} download onClick={event=>{event.preventDefault();openProtected('/incidents/'+item.id+'/report').catch(error=>notify(error instanceof Error?error.message:'Download failed.',true))}}><Download size={15}/> Download PDF report</a></div>
      <footer className="actions end"><Button variant="danger" onClick={()=>setRemove(true)}>Delete</Button><Button variant="primary" onClick={()=>setEdit(true)}>Edit incident</Button></footer>
    </div>}
  </Modal>}
  {(route.has('new')||(edit&&item))&&<EditIncident item={edit?item:undefined} notify={notify} close={()=>{setEdit(false);if(!edit)go('incidents')}} saved={id=>{setEdit(false);list.reload();detail.reload();go('incidents?id='+id)}}/>}
  {remove&&item&&<Modal title={'Delete '+num(item.id)+'?'} description="This removes the incident, its conversations, evidence and tickets. Uploaded logs remain available." close={()=>setRemove(false)}>
    <footer className="actions end"><Button onClick={()=>setRemove(false)}>Cancel</Button><Button variant="danger" disabled={action.busy} onClick={async()=>{if(await action.run(()=>api('/incidents/'+item.id,'DELETE'),'Incident deleted')){setRemove(false);list.reload();go('incidents')}}}>Delete incident</Button></footer>
  </Modal>}
  </>
}


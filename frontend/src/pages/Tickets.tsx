import Markdown from 'react-markdown'
import { useEffect,useState } from 'react'
import { Plus } from 'lucide-react'
import { api,params } from '../api'
import { useAction,useQuery } from '../hooks'
import { Badge,Button,Card,Field,Heading,Modal,Select,State,Table,date,num,severities } from '../components/ui'
import type { Incident,Ticket } from '../types'
import type { Notify } from './Incidents'

const states=['Open','Assigned','Waiting','Investigating','Awaiting Information','Awaiting Action','Resolved','Escalated','Closed']

export function Tickets({notify,route,go}:{notify:Notify;route:URLSearchParams;go:(path:string)=>void}) {
  const [status,setStatus]=useState(''),[priority,setPriority]=useState(''),[q,setQ]=useState(''),[sort,setSort]=useState('recent')
  const id=route.get('id')
  const creating=route.has('new')
  const tickets=useQuery<Ticket[]>('/tickets'+params({status,q,sort,...(priority?{priority:priority.slice(1)}:{})}))
  const incidents=useQuery<Incident[]>(creating?'/incidents':null)
  const requested=useQuery<Ticket>(id?'/tickets/'+id:null)
  const item=requested.data
  const action=useAction(notify)
  useEffect(()=>{
    if(!tickets.data?.some(x=>['queued','running'].includes(x.analysis_state))&&!['queued','running'].includes(item?.analysis_state??''))return
    const timer=window.setInterval(()=>{tickets.reload();if(id)requested.reload()},3000)
    return ()=>clearInterval(timer)
  },[tickets.data?.some(x=>['queued','running'].includes(x.analysis_state)),item?.analysis_state,id])
  const close=()=>go('tickets')
  return <><Heading title="Tickets" description="Review support issues by priority, assignment, and status.">
    <Button variant="primary" onClick={()=>go('tickets?new=1')}><Plus size={17}/> New ticket</Button>
  </Heading><Card><div className="filters">
    <input aria-label="Search tickets" placeholder="Search issue or team" value={q} onChange={e=>setQ(e.target.value)}/>
    <Select placeholder="All statuses" value={status} items={states} onChange={setStatus}/>
    <Select placeholder="All priorities" value={priority} items={['P1','P2','P3','P4']} onChange={setPriority}/>
    <select aria-label="Sort tickets" value={sort} onChange={e=>setSort(e.target.value)}><option value="recent">Last updated</option><option value="priority">Priority</option></select>
  </div>
  {!tickets.data?<State loading={tickets.loading} error={tickets.error}/>:<Table headers={['Ticket','Issue','Priority','Status','Updated','Team']} rows={tickets.data.map(x=>[
    <a className="text-link mono" href={'#tickets?id='+x.id}>{num(x.id,'TKT')}</a>,<span className="ticket-title" title={x.description}>{x.title}</span>,
    <Badge>{'P'+x.priority}</Badge>,<>{x.status}{['queued','running'].includes(x.analysis_state)&&<small className="muted"> · {x.analysis_state==='queued'?'Queued':'Analyzing'}</small>}</>,
    date(x.updated),x.team
  ])}/>}
  </Card>
  {(creating||id)&&<Modal title={id?num(Number(id),'TKT'):'New support ticket'} close={close}>
  {id&&!item?<State loading={requested.loading} error={requested.error}/>:<>
  {item&&<div className="form-grid">
    <p><Badge>{'P'+item.priority}</Badge> {item.analysis?.provisional?'Provisional priority':'Current priority'} · {item.analysis_state}</p>
    <section className="ticket-issue" aria-label="Issue details">
      <h3>{item.title}</h3>
      <div className="assistant-markdown"><Markdown skipHtml>{item.description}</Markdown></div>
    </section>
    {item.analysis?.error&&<State error={item.analysis.error}/>}
    {item.analysis?.question&&<p><strong>Awaiting information</strong> ? {item.analysis.question}</p>}
    {item.analysis?.recommended_team&&<p><strong>Suggested team</strong> ? {item.analysis.recommended_team}</p>}
    {item.analysis?.conversation_id&&<a className="text-link" href={'#copilot?id='+item.analysis.conversation_id}>Continue in AI Assistant</a>}
    {item.analysis?.summary&&<p>{item.analysis.summary}</p>}
    {item.analysis?.next_action&&<p><strong>Next action</strong> {item.analysis.next_action}</p>}
    {item.analysis?.recommendation&&<p><strong>Recommended solution</strong> {item.analysis.recommendation}</p>}
    {item.analysis?.possible_duplicate&&<a className="text-link" href={'#tickets?id='+item.analysis.possible_duplicate}>Review possible duplicate</a>}
    <div className="actions wrap"><a className="text-link" href={'#incidents?id='+item.incident_id}>Open incident</a>
      <Button disabled={action.busy||item.analysis_state==='running'} onClick={async()=>{if(await action.run(()=>api('/tickets/'+item.id+'/reanalyze','POST'),'Analysis queued')){requested.reload();tickets.reload()}}}>Reanalyze</Button>
    </div>
  </div>}
  <form className="form-grid" key={item?.id??'new'} onSubmit={async e=>{
    e.preventDefault()
    const form=Object.fromEntries(new FormData(e.currentTarget))
    const file = form.log_file
    const attaching = file instanceof File && file.size>0
    delete form.log_file
    const saved=await action.run(()=>api<Ticket>(item?'/tickets/'+item.id:'/tickets',item?'PUT':'POST',{
      ...form,defer_analysis:!item&&attaching,incident_id:item?.incident_id??(Number(form.incident_id)||null),
      priority_override:form.priority_override?Number(form.priority_override):null,summary:item?.summary??''
    }),item?'Ticket saved':'Ticket saved and queued')
    if(saved){
      if(file instanceof File&&file.size){
        const attachment=new FormData();attachment.set('file',file);attachment.set('incident_id',String(saved.incident_id))
        const linked=await action.run(()=>api('/logs','POST',attachment),'Log attached')
        if(!item) await action.run(()=>api('/tickets/'+saved.id+'/reanalyze','POST'),'Analysis queued')
        else if(linked&&item.analysis?.conversation_id&&item.analysis.question) await action.run(
          ()=>api('/conversations/'+item.analysis?.conversation_id+'/commands','POST',{action:'investigate',body:'New logs have been attached.'}),
          'Investigation resumed')
      }
      tickets.reload();if(item)requested.reload();else go('tickets?id='+saved.id)
    }
  }}>
    {!item&&<Field label="Linked incident (optional)"><select name="incident_id"><option value="">Create from this ticket</option>{incidents.data?.map(x=><option key={x.id} value={x.id}>{num(x.id)} · {x.title}</option>)}</select></Field>}
    <Field label="Short title"><input name="title" maxLength={100} defaultValue={item?.title??""}/></Field>
    <Field label="Attach log"><input name="log_file" type="file" accept=".csv,.json,.txt,.log"/></Field>
    <Field label="Issue"><textarea name="description" rows={item&&item.description.length>300?14:3} maxLength={4000} defaultValue={item?.description} required/></Field>
    <div className="form-pair">
      <Field label="Reported severity"><select name="severity" defaultValue={item?.severity??'Medium'}>{severities.map(x=><option key={x}>{x}</option>)}</select></Field>
      <Field label="Priority override"><select name="priority_override" defaultValue=""><option value="">Keep automatic or saved priority</option>{[1,2,3,4].map(x=><option key={x} value={x}>P{x}</option>)}</select></Field>
      <Field label="Status"><select name="status" defaultValue={item?.status??'Open'}>{states.map(x=><option key={x}>{x}</option>)}</select></Field>
      <Field label="Assigned team"><input name="team" required defaultValue={item?.team??'Service Desk'}/></Field>
    </div>
    <footer className="actions end"><Button variant="primary" disabled={action.busy}>Save ticket</Button></footer>
  </form></>}
  </Modal>}
  </>
}


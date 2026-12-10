import { useEffect,useState } from 'react'
import { Plus } from 'lucide-react'
import { api,params } from '../api'
import { useAction,useQuery } from '../hooks'
import { Badge,Button,Card,Field,Heading,Modal,Select,State,Table,date,num,severities } from '../components/ui'
import type { Incident,Ticket } from '../types'
import type { Notify } from './Incidents'
const states=['Open','Assigned','Waiting','Closed']

export function Tickets({notify,route,go}:{notify:Notify;route:URLSearchParams;go:(path:string)=>void}) {
  const [status,setStatus]=useState(''),[severity,setSeverity]=useState('')
  const [selected,setSelected]=useState<Ticket|null|undefined>()
  const tickets=useQuery<Ticket[]>('/tickets'+params({status,severity})),incidents=useQuery<Incident[]>('/incidents')
  const action=useAction(notify)
  const id=route.get('id')
  const requested=useQuery<Ticket>(id?'/tickets/'+id:null)
  useEffect(()=>{if(requested.data)setSelected(requested.data)},[requested.data])
  function close(){setSelected(undefined);if(id)go('tickets')}
  return <><Heading title="Tickets" description="Assign follow-up work and track local, simulated support handoffs.">
    <Button variant="primary" onClick={()=>setSelected(null)}><Plus size={17}/> New ticket</Button>
  </Heading><Card><div className="filters"><Select placeholder="All statuses" value={status} items={states} onChange={setStatus}/><Select placeholder="All severities" value={severity} items={severities} onChange={setSeverity}/></div>
  {!tickets.data?<State loading={tickets.loading} error={tickets.error}/>:<Table headers={['Ticket','Incident','Description','Severity','Status','Team','Created']} rows={tickets.data.map(x=>[
    <button className="text-link mono" onClick={()=>setSelected(x)}>{num(x.id,'TKT')}{x.simulated&&<small className="muted">Simulated</small>}</button>,<a className="text-link mono" href={'#incidents?id='+x.incident_id}>{num(x.incident_id)}</a>,x.description,<Badge>{x.severity}</Badge>,<Badge>{x.status}</Badge>,x.team,date(x.created)])}/>}
  </Card>
  {selected!==undefined&&<Modal title={selected?num(selected.id,'TKT'):'New support ticket'} close={close}><form className="form-grid" onSubmit={async e=>{
    e.preventDefault()
    const form=Object.fromEntries(new FormData(e.currentTarget))
    if(await action.run(()=>api(selected?'/tickets/'+selected.id:'/tickets',selected?'PUT':'POST',{...form,incident_id:Number(form.incident_id)}),'Ticket saved')){close();tickets.reload()}
  }}>
    <Field label="Associated incident"><select key={incidents.data?'ready':'loading'} required name="incident_id" defaultValue={selected?.incident_id??''}><option value="">Choose an incident</option>{incidents.data?.map(x=><option key={x.id} value={x.id}>{num(x.id)} · {x.title}</option>)}</select></Field>
    <Field label="Description"><textarea name="description" rows={3} defaultValue={selected?.description} required/></Field>
    <div className="form-pair"><Field label="Severity"><select name="severity" defaultValue={selected?.severity??'Medium'}>{severities.map(x=><option key={x}>{x}</option>)}</select></Field><Field label="Status"><select name="status" defaultValue={selected?.status??'Open'}>{states.map(x=><option key={x}>{x}</option>)}</select></Field></div>
    <Field label="Support team"><input name="team" required defaultValue={selected?.team??'Network Operations'}/></Field>
    <Field label="Investigation summary"><textarea name="summary" rows={4} defaultValue={selected?.summary}/></Field>
    <footer className="actions end"><Button variant="primary" disabled={action.busy||incidents.loading}>{action.busy?'Saving…':'Save ticket'}</Button></footer>
  </form></Modal>}
  </>
}


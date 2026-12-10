import { ArrowUpRight, ClipboardList, Clock3, CircleCheck, CircleAlert, Plus, Upload, MessagesSquare, SearchCheck, Gauge, FlaskConical } from 'lucide-react'
import { Badge,Button,Card,Heading,State,Table,date,num } from '../components/ui'
import { Trend } from '../components/charts'
import { useQuery } from '../hooks'
import type { DashboardData } from '../types'

export function Dashboard({go}:{go:(path:string)=>void}) {
  const {data,loading,error}=useQuery<DashboardData>('/dashboard')
  return <><Heading title="Operations dashboard" description="Monitor incident volume, resolution progress and recent activity.">
    <Button onClick={()=>go('copilot?demo=1')}><FlaskConical size={16}/> Run demo</Button>
    <Button onClick={()=>go('logs?upload=1')}><Upload size={16}/> Upload logs</Button>
    <Button variant="primary" onClick={()=>go('incidents?new=1')}><Plus size={17}/> New incident</Button>
  </Heading>
  {!data?<State loading={loading} error={error}/>:<>
    <div className="metrics">{[
      {label:'Total incidents',value:data.total,icon:ClipboardList,tone:'blue'},
      {label:'Open',value:data.statuses.Open??0,icon:Clock3,tone:'blue'},
      {label:'Investigating',value:data.statuses.Investigating??0,icon:SearchCheck,tone:'purple'},
      {label:'Resolved',value:data.statuses.Resolved??0,icon:CircleCheck,tone:'green'},
      {label:'Escalated',value:data.statuses.Escalated??0,icon:CircleAlert,tone:'red'},
      {label:'Resolution rate',value:data.resolution_rate+'%',icon:Gauge,tone:'blue'},
    ].map(({label,value,icon:Icon,tone})=><Card key={label} className="metric"><div><span className="muted">{label}</span><strong>{value}</strong></div><span className={'metric-icon '+tone}><Icon size={17}/></span></Card>)}</div>
    <div className="grid-pair">
      <Card title="Incident trend" action={<span className="muted">Created per day</span>}><Trend data={data.trends} area/></Card>
      <Card title="Incidents by category"><Trend data={data.categories}/></Card>
    </div>
    <div className="grid-pair">
      <Card title="Recent incidents" action={<a className="text-link" href="#incidents">All incidents <ArrowUpRight size={14}/></a>}>
        <Table headers={['Incident','Status','Severity']} rows={data.recent.slice(0,6).map(item=>[
          <button className="text-link" onClick={()=>go('incidents?id='+item.id)}><span className="mono">{num(item.id)}</span> {item.title.replace('[Synthetic] ','')}{item.synthetic&&<small className="muted">Synthetic</small>}</button>,<Badge>{item.status}</Badge>,<Badge>{item.severity}</Badge>,
        ])}/>
      </Card>
      <Card title="Recent activity" action={<Button onClick={()=>go('copilot')} variant="ghost"><MessagesSquare size={15}/> Open Copilot</Button>}>
        {data.activity.length?<ul className="timeline">{data.activity.map(item=><li key={item.id}><span className="timeline-dot"/><div><strong>{item.event}</strong><small>{item.incident_id?num(item.incident_id)+' · ':''}{date(item.created)}</small></div></li>)}</ul>:<State text="No activity yet."/>}
      </Card>
    </div>
    <div className="grid-pair">
      <Card title="Recent investigations"><Table headers={['Incident','Status','Started']} rows={data.investigations.map(item=>[
        <a className="text-link mono" href={'#copilot?id='+item.conversation_id}>{num(item.incident_id)}</a>,
        <Badge>{item.state.replaceAll('_',' ')}</Badge>,date(item.created)])}/></Card>
      <Card title="Recent local tickets"><Table headers={['Ticket','Support team','Status']} rows={data.tickets.map(item=>[
        <a className="text-link mono" href={'#tickets?id='+item.id}>{num(item.id,'TKT')}</a>,
        item.team,<Badge>{item.status}</Badge>])}/></Card>
    </div>
  </>}
  </>
}


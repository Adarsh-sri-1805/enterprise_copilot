import { useEffect, useState } from 'react'
import { BookOpen, FlaskConical, MessagesSquare, Plus, Upload } from 'lucide-react'
import { Badge, Button, Card, Heading, Modal, State, Table } from '../components/ui'
import { Trend } from '../components/charts'
import { params } from '../api'
import { useQuery } from '../hooks'
import type { Activity, Point } from '../types'

type Issue = {id:number; target:'incidents'|'tickets'|'copilot'; title:string; service:string;
  priority:number; status:string; updated:string; action:string; hours?:number}
const metrics = [
  ['total','Total incidents'], ['active','Active incidents'], ['urgent','Critical and high priority'],
  ['pending','Pending tickets'], ['awaiting','Tickets awaiting action'], ['resolved','Resolved incidents'],
  ['rate','Resolution rate'], ['average','Average resolution time'], ['investigations','Ongoing investigations'],
] as const
type Metric = typeof metrics[number][0]
type Snapshot = {metrics:Record<Metric,number|null>; issues:Issue[]; priority_tickets:Issue[];
  investigations:Issue[]; analysis:Issue[]; escalation:Issue[]; recommendations:Issue[];
  recoveries:Issue[]; activity:Activity[]; recent_incidents:Issue[]; recent_tickets:Issue[];
  charts:Record<'incidents'|'categories'|'priorities'|'ticket_status'|'resolutions'|'resolution_time',Point[]>}

const href = (row:Issue) => '#'+row.target+'?id='+row.id
const updated = (value:string) => new Date(value).toLocaleString(undefined,{dateStyle:'short',timeStyle:'short'})

function IssueTable({items,timing=false}:{items:Issue[];timing?:boolean}) {
  return <Table headers={['Issue','Service or device','Priority','Status','Latest update',timing?'Resolution time':'Next action']}
    rows={items.map(item=>[<a className="text-link" href={href(item)}>{item.title}</a>,
      item.service,<Badge>{'P'+item.priority}</Badge>,<Badge>{item.status}</Badge>,updated(item.updated),
      timing?String(item.hours)+' h':item.action])}/>
}

function OutcomeList({items,empty}:{items:Issue[];empty:string}) {
  return items.length?<ul className="plain-list">{items.map(row=><li key={row.target+row.id}>
    <a className="text-link" href={href(row)}>{row.title}</a>
    <p>{row.action}</p><small className="muted">{row.status} · {updated(row.updated)}</small>
  </li>)}</ul>:<State text={empty}/>
}

export function Dashboard({go}:{go:(path:string)=>void}) {
  const [days,setDays]=useState(0)
  const [selection,setSelection]=useState<{metric:Metric;label:string}|null>(null)
  const [offset,setOffset]=useState(0)
  const dashboard=useQuery<Snapshot>('/dashboard'+params({days}))
  const records=useQuery<{rows:Issue[];total:number}>(selection?'/dashboard/records'+params({days,metric:selection.metric,offset}):null)
  const data=dashboard.data
  const working=!!(data?.investigations.length||data?.analysis.length)
  useEffect(()=>{
    const refresh=()=>{if(!document.hidden)dashboard.reload()}
    document.addEventListener('visibilitychange',refresh)
    window.addEventListener('focus',refresh)
    // Refresh while background work is active; use a slower cadence otherwise.
    const timer=window.setInterval(refresh,working?12000:60000)
    return ()=>{clearInterval(timer);document.removeEventListener('visibilitychange',refresh);window.removeEventListener('focus',refresh)}
  },[days,working])
  return <>
    <Heading title="Dashboard" description="Current IT support work and historical activity from saved records.">
      <select aria-label="Historical date range" value={days} onChange={e=>setDays(Number(e.target.value))}>
        <option value={0}>All time</option><option value={7}>Last 7 days</option>
        <option value={30}>Last 30 days</option><option value={90}>Last 90 days</option><option value={365}>Last year</option>
      </select>
      <Button onClick={dashboard.reload}>Refresh</Button>
    </Heading>
    <div className="actions wrap">
      <Button variant="primary" onClick={()=>go('copilot?new=1')}><MessagesSquare size={15}/> AI Assistant</Button>
      <Button onClick={()=>go('tickets?new=1')}><Plus size={15}/> Create ticket</Button>
      <Button onClick={()=>{setOffset(0);setSelection({metric:'active',label:'Active incidents'})}}>View active issues</Button>
      <Button onClick={()=>go('copilot?logs=1')}><Upload size={15}/> Upload logs</Button>
      <Button onClick={()=>go('knowledge?upload=1')}><BookOpen size={15}/> Add knowledge documents</Button>
      <Button onClick={()=>go('copilot?demo=1')}><FlaskConical size={15}/> Run demo</Button>
    </div>
    {!data?<State loading={dashboard.loading} error={dashboard.error}/>:<>
      <div className="metrics dashboard-metrics">{metrics.map(([key,label])=>{
        const value=data.metrics[key]
        return <button key={key} type="button" className="card metric dashboard-metric"
          onClick={()=>{setOffset(0);setSelection({metric:key,label})}}>
          <span>{label}</span><strong>{value===null?'—':key==='rate'?value+'%':key==='average'?value+' h':value.toLocaleString()}</strong>
        </button>
      })}</div>
      <p className="muted">The date range applies to historical analytics. Resolution rate is resolved incidents divided by incidents created in the range. Average resolution time uses resolved incidents in that group with a recorded resolution timestamp. Current workload cards include all open work.</p>
      <Card title="Current issues" action={<a href="#incidents" className="text-link">Manage incidents</a>}>
        <IssueTable items={data.issues}/>
      </Card>
      <Card title="High-priority tickets" action={<a href="#tickets" className="text-link">All tickets</a>}>
        <IssueTable items={data.priority_tickets}/>
      </Card>
      <div className="grid-pair">
        <Card title="Incident trend"><Trend area data={data.charts.incidents} name="Incidents created"/></Card>
        <Card title="Resolution trend"><Trend area data={data.charts.resolutions} name="Recorded resolutions"/></Card>
        <Card title="Incident categories"><Trend data={data.charts.categories} name="Incidents"/></Card>
        <Card title="Ticket priorities"><Trend data={data.charts.priorities} name="Tickets"/></Card>
        <Card title="Ticket statuses"><Trend data={data.charts.ticket_status} name="Tickets"/></Card>
        <Card title="Average resolution time trend">{data.charts.resolution_time.length
          ?<Trend area data={data.charts.resolution_time} name="Average hours" fractional/>
          :<State text="Resolution durations are needed on at least two dates to show a trend."/>}</Card>
      </div>
      <div className="grid-pair">
        <Card title="Recommended solutions"><OutcomeList items={data.recommendations} empty="No open recommendations."/></Card>
        <Card title="Investigations in progress"><OutcomeList items={data.investigations} empty="No investigations running."/></Card>
        <Card title="Tickets queued or being analyzed"><OutcomeList items={data.analysis} empty="No tickets in the analysis queue."/></Card>
        <Card title="Escalations to review"><OutcomeList items={data.escalation} empty="No open escalations."/></Card>
        <Card title="Recently verified recoveries"><OutcomeList items={data.recoveries} empty="No verified recoveries recorded."/></Card>
        <Card title="Recent activity and alerts"><ul className="plain-list">{data.activity.map(item=><li key={item.id}>
          {item.incident_id?<a className="text-link" href={'#incidents?id='+item.incident_id}>{item.event}</a>:item.event}
          <small className="muted"> · {updated(item.created)}</small>
        </li>)}</ul></Card>
      </div>
      <div className="grid-pair">
        <Card title="Recent incidents"><OutcomeList items={data.recent_incidents} empty="No incidents in this date range."/></Card>
        <Card title="Recent tickets"><OutcomeList items={data.recent_tickets} empty="No tickets in this date range."/></Card>
      </div>
    </>}
    {selection&&<Modal title={selection.label} close={()=>setSelection(null)}>
      {!records.data?<State loading={records.loading} error={records.error}/>:<>
        {selection.metric==='rate'&&<p className="muted">Incident cohort used to calculate the resolution rate.</p>}
        <IssueTable items={records.data.rows} timing={selection.metric==='average'}/>
        {records.data.total>30&&<div className="actions pagination">
          <Button disabled={offset===0} onClick={()=>setOffset(offset-30)}>Previous</Button>
          <span>{offset+1}–{Math.min(offset+30,records.data.total)} of {records.data.total}</span>
          <Button disabled={offset+30>=records.data.total} onClick={()=>setOffset(offset+30)}>Next</Button>
        </div>}
      </>}
    </Modal>}
  </>
}


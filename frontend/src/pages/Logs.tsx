import { useState } from 'react'
import { Search,Upload } from 'lucide-react'
import { api,params } from '../api'
import { useAction,useQuery } from '../hooks'
import { Badge,Button,Card,Field,Heading,Modal,Select,State,Table,num } from '../components/ui'
import { Trend } from '../components/charts'
import type { Incident,LogDetail,LogFile } from '../types'
import type { Notify } from './Incidents'

export function Logs({route,go,notify}:{route:URLSearchParams;go:(path:string)=>void;notify:Notify}) {
  const files=useQuery<LogFile[]>('/logs'),incidents=useQuery<Incident[]>('/incidents')
  const [q,setQ]=useState(''),[asset,setAsset]=useState(''),[level,setLevel]=useState(''),[connection,setConnection]=useState(''),[offset,setOffset]=useState(0)
  const id=route.get('id')??files.data?.[0]?.id
  const [code,setCode]=useState(''),[since,setSince]=useState('')
  const detail=useQuery<LogDetail>(id?'/logs/'+id+params({q,asset,level,connection,offset,code,...(since?{since:new Date(since).toISOString()}:{})}):null)
  const data=detail.data
  const action=useAction(notify)
  return <><Heading title="Log analyzer" description="Inspect connection events, error patterns and device activity.">
    <Button variant="primary" onClick={()=>go('logs?upload=1')}><Upload size={16}/> Upload logs</Button>
  </Heading>
  {!files.data?<State loading={files.loading} error={files.error}/>:!files.data.length?<State text="Upload a log file to begin."/>:<>
    <Card><div className="filters"><Field label="Log file"><select value={id??''} onChange={e=>{setAsset('');setLevel('');setOffset(0);go('logs?id='+e.target.value)}}>{files.data.map(file=><option key={file.id} value={file.id}>{file.name}</option>)}</select></Field>
      {data&&<Field label="Associated incident"><select aria-label="Associated incident" disabled={action.busy} value={data.file.incident_id??''} onChange={async e=>{const value=e.target.value;if(await action.run(()=>api('/logs/'+id+'/association'+(value?params({incident_id:value}):''),'PUT'),'Association updated'))detail.reload()}}><option value="">Unassigned</option>{incidents.data?.map(x=><option key={x.id} value={x.id}>{num(x.id)} · {x.title}</option>)}</select></Field>}
    </div></Card>
    <Card><div className="filters"><label className="search"><Search size={16}/><input aria-label="Search log events" placeholder="Search events, messages or error codes" value={q} onChange={e=>{setQ(e.target.value);setOffset(0)}}/></label>
      <Select placeholder="All devices" items={data?.assets??(asset?[asset]:[])} value={asset} onChange={x=>{setAsset(x);setOffset(0)}}/>
      <Select placeholder="All levels" items={data?.levels??(level?[level]:[])} value={level} onChange={x=>{setLevel(x);setOffset(0)}}/>
      <input aria-label="Error code" placeholder="Exact error code" value={code} onChange={e=>{setCode(e.target.value);setOffset(0)}}/><input type="datetime-local" aria-label="From timestamp" value={since} onChange={e=>{setSince(e.target.value);setOffset(0)}}/><Select placeholder="All connection states" items={['connected','disconnected','unknown']} value={connection} onChange={x=>{setConnection(x);setOffset(0)}}/>
    </div></Card>
    {!data?<State loading={detail.loading} error={detail.error}/>:<>
      <div className="grid-pair"><Card title="Event timeline"><Trend data={data.timeline} area/></Card><Card title="Error distribution"><Trend data={data.errors}/></Card></div>
      <Card title="Detected patterns">{data.patterns.length?<div className="actions wrap">{data.patterns.map(item=><span className="pattern" key={item.label}>{item.label} <strong>{item.count}</strong></span>)}</div>:<State text="No matching error or recovery patterns."/>}</Card>
      <Card title="Event preview" action={<span className="muted">{data.total} events · {data.connection_events} connection events</span>}><Table headers={['Timestamp (UTC)','Device','Level','Event','Error code','Connection','Message']} rows={data.events.map(x=>[<span className="mono">{x.timestamp.slice(0,19).replace('T',' ')}</span>,x.asset_id,<Badge>{x.level}</Badge>,x.event,x.code||'—',x.connection,x.message])}/>
        {data.total>30&&<footer className="actions end pagination"><Button disabled={!offset} onClick={()=>setOffset(offset-30)}>Previous</Button><span>{offset+1}–{Math.min(offset+30,data.total)}</span><Button disabled={offset+30>=data.total} onClick={()=>setOffset(offset+30)}>Next</Button></footer>}
      </Card>
    </>}
  </>}
  {route.has('upload')&&<Modal title="Upload VPN logs" description="CSV, JSON, TXT or LOG, up to 5 MB. Use timestamps with a UTC offset." close={()=>go('logs')}>
    <form className="form-grid" onSubmit={async e=>{e.preventDefault();const form=new FormData(e.currentTarget);if(!form.get('incident_id'))form.delete('incident_id');const result=await action.run(()=>api<LogFile>('/logs','POST',form),'Logs uploaded');if(result){setAsset('');setLevel('');setQ('');setConnection('');setOffset(0);files.reload();go('logs?id='+result.id)}}}>
      <Field label="Log file"><input type="file" name="file" accept=".csv,.json,.txt,.log" required/></Field>
      <Field label="Associate incident"><select name="incident_id" key={incidents.data?'ready':'loading'} defaultValue={route.get('incident')??''}><option value="">Unassigned</option>{incidents.data?.map(x=><option key={x.id} value={x.id}>{num(x.id)} · {x.title}</option>)}</select></Field>
      <footer className="actions end"><Button variant="primary" disabled={action.busy}>{action.busy?'Uploading…':'Upload'}</Button></footer>
    </form>
  </Modal>}
  </>
}


import { useEffect,useState } from 'react'
import { ArrowRight, FlaskConical, Plus, Send, Upload } from 'lucide-react'
import { api } from '../api'
import { useAction,useQuery } from '../hooks'
import { Badge,Button,Card,Field,Heading,Modal,State,num } from '../components/ui'
import { Citations,Findings,Recommendation,Timeline } from '../components/investigation'
import { EvidenceList,type Notify } from './Incidents'
import type { Asset,Conversation,ConversationDetail,Incident } from '../types'
import type { Demo,Snapshot } from '../investigation'

export function Copilot({notify,go,route}:{notify:Notify;go:(path:string)=>void;route:URLSearchParams}) {
  const list=useQuery<Conversation[]>('/conversations'),incidents=useQuery<Incident[]>('/incidents')
  const assets=useQuery<Asset[]>('/assets'),demos=useQuery<Demo[]>('/demo/scenarios')
  const id=route.get('id')??list.data?.[0]?.id
  const detail=useQuery<ConversationDetail>(id?'/conversations/'+id:null)
  const [create,setCreate]=useState(false),[message,setMessage]=useState('')
  const [demo,setDemo]=useState(false),[upload,setUpload]=useState(false),[confirm,setConfirm]=useState(false)
  const [mode,setMode]=useState('question'),[device,setDevice]=useState('')
  const [stream,setStream]=useState<{id:string; data:Snapshot}>()
  const action=useAction(notify)
  const active=detail.data
  const live=stream?.id===String(id)?stream.data:undefined
  const run=live?.run??active?.run
  const evidence=active?.context.evidence??[]
  const waiting=run?.state==='needs_details'||run?.state==='needs_logs'

  useEffect(()=>{
    if(!id)return
    const sessionId=String(id)
    const source=new EventSource('/api/conversations/'+sessionId+'/events')
    let last=''
    source.onmessage=(event:MessageEvent<string>)=>{
      if(last===event.data)return
      last=event.data
      setStream({id:sessionId,data:JSON.parse(event.data) as Snapshot})
      detail.reload()
    }
    return ()=>source.close()
  },[id])

  async function command(name:string,extra:Record<string,unknown>={}){
    const result=await action.run(()=>api('/conversations/'+id+'/commands','POST',{action:name,...extra}))
    if(result)detail.reload()
    return result
  }
  async function launch(payload:Record<string,unknown>){
    const result=await action.run(()=>api<Conversation>('/copilot/launch','POST',payload),'Investigation opened')
    if(result){setCreate(false);setDemo(false);setMessage('');list.reload();go('copilot?id='+result.id)}
  }
  const canRun=!!active&&!run?.busy&&!action.busy
  return <><Heading title="AI Copilot" description="Report an incident, review the evidence and confirm recovery.">
    <Button onClick={()=>setDemo(true)}><FlaskConical size={16}/> Run demo</Button>
    <Button variant="primary" onClick={()=>setCreate(true)}><Plus size={16}/> New investigation</Button>
  </Heading>
    <div className="copilot-grid">
      <Card title="Conversations" className="conversation-list">
        {!list.data?<State loading={list.loading} error={list.error}/>:list.data.length?list.data.map(item=><button key={item.id} className={String(id)===String(item.id)?'selected':''} onClick={()=>{setMessage('');setDevice('');go('copilot?id='+item.id)}}>
          <strong>{item.title}</strong><small>{num(item.incident_id)}</small>
        </button>):<State text="No conversations yet."/>}
      </Card>
      <Card title={active?.title??'Investigation'} className="conversation">
        {!active?<State loading={detail.loading} error={detail.error} text="Start a new investigation or launch a VPN demo."/>:<>
          {run?.error&&<State error={run.error}/>}
          {run?.busy&&<p className="muted" role="status">{live?.stages.at(-1)?.label??'Queued'}{run.cancel_requested?' · cancellation requested':''}</p>}
          <div className="messages">{active.messages.length?active.messages.map(note=><article key={note.id} className="message">
            <div className="section-head"><strong>{note.role==='operator'?'Operator':'Copilot'}</strong><small className="muted">{new Date(note.created).toLocaleString()}</small></div>
            <p>{note.body.split('\n\nEvidence:')[0]}</p>
            <Citations evidence={evidence} ids={note.role==='assistant'?note.body.match(/EV-[a-f0-9]{20}\b/g):[]}/>
          </article>):<State text="Record the issue or ask a question about this incident."/>}</div>
          <form className="composer" onSubmit={async e=>{e.preventDefault();if(await command(waiting?'answer':mode,{body:message,asset_id:device||undefined})){setMessage('');setDevice('')}}}>
            <Field label={waiting?'Reply to Copilot':'Message'}><textarea placeholder={waiting?'Provide the requested details':'Ask about findings or describe new evidence'} value={message} onChange={e=>setMessage(e.target.value)} rows={3} maxLength={4000} required/></Field>
            {waiting&&!active.context.synthetic&&<Field label="Associate device"><select value={device} onChange={e=>setDevice(e.target.value)}><option value="">Keep current device</option>{assets.data?.map(x=><option value={x.id} key={x.id}>{x.id} · {x.owner}</option>)}</select></Field>}
            <div className="actions wrap">
              {!waiting&&<select aria-label="Message purpose" value={mode} onChange={e=>setMode(e.target.value)}><option value="question">Ask a follow-up question</option><option value="investigate">Reconsider with new evidence</option></select>}
              <Button variant="primary" disabled={!canRun||!message.trim()}><Send size={15}/> {waiting?'Continue investigation':'Send message'}</Button>
            </div>
          </form>
        </>}
      </Card>
      {active&&<div className="side-stack">
        <Card title="Incident context"><a className="text-link" href={'#incidents?id='+active.incident_id}>{num(active.incident_id)} <ArrowRight size={14}/></a>
          <p className="context-title">{active.context.title}</p><div className="actions wrap"><Badge>{active.context.status}</Badge><Badge>{active.context.severity}</Badge></div>
          <p className="muted">{run?.intake?.service??active.context.category} · {active.context.asset?.id??'No device assigned'}</p>
        </Card>
        <Card title="Investigation actions"><div className="side-stack">
          <Button onClick={()=>setUpload(true)}><Upload size={15}/> Attach log file</Button>
          {run?.busy?<Button onClick={()=>void command('cancel')} disabled={run.cancel_requested||action.busy}>Cancel run</Button>:<>
            {(!run||(run.state==='ready'&&!run.error))&&<Button disabled={!canRun} onClick={()=>void command('investigate')}>Run investigation</Button>}
            {(run?.error||['cancelled','interrupted'].includes(run?.state??''))&&<Button disabled={!canRun} onClick={()=>void command('retry')}>Retry</Button>}
            {waiting&&<Button disabled={!canRun} onClick={()=>void command('investigate')}>Reconsider attached logs</Button>}
            {run?.ticket_id?<a className="text-link" href={'#tickets?id='+run.ticket_id}>{num(run.ticket_id,'TKT')} · Local support</a>:run?.state!=='resolved'&&<Button disabled={!canRun} onClick={()=>void command('escalate')}>Escalate incident</Button>}
          </>}
        </div></Card>
        <Card title="Investigation timeline"><div className="stage-scroll"><Timeline items={live?.stages??[]}/></div></Card>
      </div>}
    </div>
    {active&&<>
      {run?.proposal&&<Card title="Resolution and recovery">
        <Recommendation proposal={run.proposal} evidence={evidence} run={run}/>
        <footer className="actions wrap resolution-controls">
          {run.state==='awaiting_approval'&&<>
            {active.context.synthetic&&<Button variant="primary" disabled={!canRun} onClick={()=>void command('approve',{proposal_id:run.proposal?.id})}>Approve simulated action</Button>}
            <Button disabled={!canRun} onClick={()=>void command('manual_complete',{proposal_id:run.proposal?.id})}>Confirm manual action completed</Button>
            <Button disabled={!canRun} onClick={()=>void command('reject',{proposal_id:run.proposal?.id})}>Reject recommendation</Button>
          </>}
          {['awaiting_verification','recovery_failed'].includes(run.state)&&<>
            <Button variant="primary" disabled={!canRun} onClick={()=>void command('verify')}>Verify recovery</Button>
            <Button disabled={!canRun} onClick={()=>setConfirm(true)}>Confirm recovery as operator</Button>
          </>}
          {['rejected','recovery_failed','awaiting_approval'].includes(run.state)&&<Button disabled={!canRun} onClick={()=>void command('alternative')}>Request alternative resolution</Button>}
        </footer>
      </Card>}
      <Findings hypotheses={active.hypotheses} diagnostics={active.diagnostics} evidence={evidence}/>
      <Card title="Investigation evidence"><EvidenceList items={evidence}/></Card>
    </>}
    {create&&<Modal title="New investigation" description="Describe an issue or choose an existing incident." close={()=>setCreate(false)}>
      <form className="form-grid" onSubmit={async e=>{e.preventDefault();const data=new FormData(e.currentTarget);const body=String(data.get('body')).trim();const incidentId=Number(data.get('incident'));if(!body&&!incidentId){notify('Enter an incident report or choose an existing incident.',true);return}await launch({body:body||undefined,incident_id:incidentId||undefined,asset_id:data.get('asset')||undefined})}}>
        <Field label="Incident report"><textarea name="body" rows={4} maxLength={4000} placeholder="My VPN keeps disconnecting every five minutes."/></Field>
        <Field label="Existing incident"><select name="incident"><option value="">Create from report</option>{incidents.data?.map(x=><option value={x.id} key={x.id}>{num(x.id)} · {x.title}</option>)}</select></Field>
        <Field label="Affected device"><select name="asset"><option value="">Unknown or already assigned</option>{assets.data?.map(x=><option value={x.id} key={x.id}>{x.id} · {x.owner}</option>)}</select></Field>
        <footer className="actions end"><Button variant="primary" disabled={action.busy}>Start investigation</Button></footer>
      </form>
    </Modal>}
    {(demo||route.has('demo'))&&<Modal title="Run a synthetic VPN demo" description="Each demo starts a new incident and uses its original pre-action telemetry." close={()=>{setDemo(false);if(route.has('demo'))go(id?'copilot?id='+id:'copilot')}}>
      <form className="form-grid" onSubmit={async e=>{e.preventDefault();await launch({demo:Number(new FormData(e.currentTarget).get('demo'))})}}>
        <Field label="Scenario"><select name="demo" required><option value="">Choose a scenario</option>{demos.data?.map(x=><option key={x.id} value={x.id}>{x.asset_id} · {x.title}</option>)}</select></Field>
        <footer className="actions end"><Button variant="primary" disabled={action.busy||demos.loading}>Start demo</Button></footer>
      </form>
    </Modal>}
    {upload&&active&&<Modal title="Attach incident logs" description="CSV, JSON, TXT or LOG. For verification, capture events after recording the remediation." close={()=>setUpload(false)}>
      <form className="form-grid" onSubmit={async e=>{e.preventDefault();const data=new FormData(e.currentTarget);data.set('incident_id',String(active.incident_id));if(await action.run(()=>api('/logs','POST',data),'Log file attached')){setUpload(false);detail.reload()}}}>
        <Field label="Log file"><input type="file" name="file" accept=".csv,.json,.txt,.log" required/></Field>
        <footer className="actions end"><Button variant="primary" disabled={action.busy}>Attach logs</Button></footer>
      </form>
    </Modal>}
    {confirm&&<Modal title="Confirm recovery" description="Record how you observed recovery. The incident will be marked as operator-confirmed." close={()=>setConfirm(false)}>
      <form className="form-grid" onSubmit={async e=>{e.preventDefault();if(await command('confirm_recovery',{body:new FormData(e.currentTarget).get('body')}))setConfirm(false)}}>
        <Field label="Observed recovery"><textarea name="body" rows={3} required maxLength={4000}/></Field>
        <footer className="actions end"><Button disabled={action.busy} variant="primary">Confirm and resolve</Button></footer>
      </form>
    </Modal>}
  </>
}


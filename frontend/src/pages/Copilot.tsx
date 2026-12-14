import Markdown from 'react-markdown'
import { useEffect,useState } from 'react'
import { formatAssistant } from '../lib/assistantText'
import { ArrowRight, FlaskConical, Plus, Send, Upload } from 'lucide-react'
import { api,apiUrl,openProtected,ticketUrl } from '../api'
import { useAction,useQuery } from '../hooks'
import { Badge,Button,Card,Field,Heading,Modal,State,num } from '../components/ui'
import { Citations,Recommendation,TicketDraftView } from '../components/investigation'
import { EvidenceList,type Notify } from './Incidents'
import type { Asset,Conversation,ConversationDetail,Incident } from '../types'
import type { Demo,Snapshot } from '../investigation'

export function Copilot({notify,go,route}:{notify:Notify;go:(path:string)=>void;route:URLSearchParams}) {
  const list=useQuery<Conversation[]>('/conversations'),incidents=useQuery<Incident[]>('/incidents')
  const assets=useQuery<Asset[]>('/assets'),demos=useQuery<Demo[]>('/demo/scenarios')
  const id=route.get('id')??list.data?.[0]?.id
  const detail=useQuery<ConversationDetail>(id?'/conversations/'+id:null)
  const [create,setCreate]=useState(false),[message,setMessage]=useState('')
  const [demo,setDemo]=useState(false),[upload,setUpload]=useState(route.has("logs")),[confirm,setConfirm]=useState(false)
  const [attachmentKind,setAttachmentKind]=useState("logs")
  const [device,setDevice]=useState('')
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
    let source:EventSource|undefined,retry:number|undefined,stopped=false,last='',delay=3000
    const reconnect=()=>{
      if(stopped)return
      window.clearTimeout(retry)
      retry=window.setTimeout(()=>void connect(),delay)
      delay=Math.min(delay*2,30000)
    }
    // Each connection uses a fresh short-lived ticket (valid 60 s, checked only when the stream opens). The browser's
    // own EventSource auto-reconnect would reuse the original URL, whose ticket has expired by then, and get a 401.
    // So on any error the stream is closed and reopened here with a new ticket, backing off up to 30 seconds.
    const connect=async()=>{
      try {
        const url=await ticketUrl('/conversations/'+sessionId+'/events')
        if(stopped)return
        const current=new EventSource(url)
        source=current
        current.onopen=()=>{delay=3000}
        current.onmessage=(event:MessageEvent<string>)=>{
          if(last===event.data)return
          last=event.data
          setStream({id:sessionId,data:JSON.parse(event.data) as Snapshot})
          detail.reload()
        }
        current.onerror=()=>{
          current.close()
          if(source===current)reconnect()
        }
      } catch {
        reconnect()
      }
    }
    void connect()
    return ()=>{stopped=true;window.clearTimeout(retry);source?.close()}
  },[id])

  // Fallback when live events don't arrive (proxy buffering, blocked stream, sleeping backend): while work is
  // running, re-read the conversation every few seconds so the page never stays stuck on a finished run.
  const busy=!!run?.busy
  useEffect(()=>{
    if(!id||!busy)return
    const timer=window.setInterval(()=>detail.reload(),4000)
    return ()=>window.clearInterval(timer)
  },[id,busy])
  useEffect(()=>{
    if(active?.run&&!active.run.busy&&stream?.data.run?.busy)setStream(undefined)
  },[active?.run?.busy])

  async function command(name:string,extra:Record<string,unknown>={}){
    const result=await action.run(()=>api<{conversation_id?:number}>('/conversations/'+id+'/commands','POST',{action:name,...extra}))
    if(result?.conversation_id&&String(result.conversation_id)!==String(id))go("copilot?id="+result.conversation_id)
    else if(result)detail.reload()
    return result
  }
  async function launch(payload:Record<string,unknown>){
    const result=await action.run(()=>api<Conversation>('/copilot/launch','POST',payload),'Investigation opened')
    if(result){setCreate(false);setDemo(false);setMessage('');list.reload();go('copilot?id='+result.id)}
  }
  const canRun=!!active&&!run?.busy&&!action.busy
  return <><Heading title="AI Assistant" description="Ask an IT question or describe a problem.">
    <Button onClick={()=>setDemo(true)}><FlaskConical size={16}/> Run demo</Button>
    <Button variant="primary" onClick={()=>setCreate(true)}><Plus size={16}/> New conversation</Button>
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
          <div className="messages">{active.messages.length?active.messages.map(note=><article key={note.id} className="message">
            <div className="section-head"><strong>{note.role==='operator'?'Operator':'Copilot'}</strong><small className="muted">{new Date(note.created).toLocaleString()}</small></div>
                        {note.role==='assistant'?<div className="assistant-markdown"><Markdown skipHtml components={{a:({href,children})=>href?.startsWith('/api/')
                          ?<a href={apiUrl(href.slice(4))} target="_blank" rel="noreferrer" onClick={event=>{event.preventDefault();void openProtected(href.slice(4),{newTab:true})}}>{children}</a>
                          :<a href={href} target="_blank" rel="noreferrer">{children}</a>}}>{formatAssistant(note.body)}</Markdown><Button variant="ghost" onClick={()=>void navigator.clipboard.writeText(note.body).then(()=>notify('Response copied')).catch(()=>notify('Clipboard is unavailable',true))}>Copy response</Button></div>:<p>{note.body}</p>}
            <Citations evidence={evidence} ids={note.role==='assistant'?note.body.match(/EV-[a-f0-9]{20}\b/g):[]}/>
          </article>):<State text="Record the issue or ask a question about this incident."/>}</div>
          <form className="composer" onSubmit={async e=>{e.preventDefault();if(await command(waiting?'answer':'question',{body:message.trim()||(waiting&&device?'The affected device is '+device+'.':message),asset_id:device||undefined})){setMessage('');setDevice('')}}}>
            <Field label={waiting?'Reply to Copilot':'Message'}><textarea placeholder={waiting?'Provide the requested details':'Ask about findings or describe new evidence'} value={message} onChange={e=>setMessage(e.target.value)} rows={3} maxLength={4000} required={!(waiting&&device)}/></Field>
            {waiting&&!active.context.synthetic&&<Field label="Associate device"><select value={device} onChange={e=>setDevice(e.target.value)}><option value="">Keep current device</option>{assets.data?.map(x=><option value={x.id} key={x.id}>{x.id} · {x.owner}</option>)}</select></Field>}
            <div className="actions wrap">
              <Button variant="primary" disabled={!canRun||(!message.trim()&&!(waiting&&device))}><Send size={15}/> {waiting?'Continue investigation':'Send message'}</Button>
            </div>
          </form>
          {run?.busy&&<div className="card assistant-lifecycle">
            <p role="status"><strong>{run.cancel_requested?'Stopping…':live?.stages.at(-1)?.label??'Request received'}</strong></p>
            <ol aria-label="Assistant progress" className="plain-list">
              {(live?.stages.length?live.stages:[{id:0,label:'Request received'}]).map((stage,index,steps)=>{
                const current=index===steps.length-1
                return <li key={stage.id} aria-current={current?'step':undefined}>
                  <span aria-hidden="true">{current?'●':'✓'}</span> {stage.label}
                </li>
              })}
            </ol>
          </div>}
        </>}
      </Card>
      {active&&<div className="side-stack">
        <Card title="Incident context"><a className="text-link" href={'#incidents?id='+active.incident_id}>{num(active.incident_id)} <ArrowRight size={14}/></a>
          <p className="context-title">{active.context.title}</p><div className="actions wrap"><Badge>{active.context.status}</Badge><Badge>{active.context.severity}</Badge></div>
          <p className="muted">{run?.intake?.service??active.context.category} · {active.context.asset?.id??'No device assigned'}</p>
        </Card>
        <Card title="Investigation actions"><div className="side-stack">
          <Button onClick={()=>setUpload(true)}><Upload size={15}/> Attach log file</Button>
          {run?.busy?<Button onClick={()=>void command('cancel')} disabled={run.cancel_requested||action.busy}>Stop</Button>:<>
            {(!run||(run.state==='ready'&&!run.error))&&<Button disabled={!canRun} onClick={()=>void command('investigate')}>Run investigation</Button>}
            {(run?.error||['cancelled','interrupted'].includes(run?.state??''))&&<Button disabled={!canRun} onClick={()=>void command('retry')}>Retry</Button>}
            {waiting&&<Button disabled={!canRun} onClick={()=>void command('investigate')}>Reconsider attached logs</Button>}
            {run?.ticket_id?<a className="text-link" href={'#tickets?id='+run.ticket_id}>{num(run.ticket_id,'TKT')} · Local support</a>:run?.state!=='resolved'&&<Button disabled={!canRun} onClick={()=>void command('escalate')}>Create support ticket</Button>}
          </>}
        </div></Card>
      </div>}
    </div>
    {active&&<>
      {!run?.proposal&&run?.verification&&<Card title="Recovery"><p>{run.verification.result==='user-confirmed'?'Operator-confirmed':run.verification.result}</p><p>{run.verification.detail}</p></Card>}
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
          {['rejected','recovery_failed','awaiting_approval'].includes(run.state)&&<Button disabled={!canRun} onClick={()=>void command('alternative')}>Still having problems</Button>}
        </footer>
      </Card>}
      {run?.ticket_draft&&<Card title="Support ticket draft" action={<span className="muted">Not submitted</span>}>
        <TicketDraftView draft={run.ticket_draft} run={run} disabled={!canRun} answer={extra=>void command('answer',extra)}/>
        {run.ticket_draft.status!=='not_required'&&<footer className="actions wrap resolution-controls">
          {run.ticket_id?<a className="text-link" href={'#tickets?id='+run.ticket_id}>{num(run.ticket_id,'TKT')} · Support ticket created</a>
            :run.state!=='resolved'&&<Button variant="primary" disabled={!canRun} onClick={()=>void command('escalate')}>Create support ticket</Button>}
        </footer>}
      </Card>}
      {evidence.length>0&&<details className="card"><summary>Sources and incident records</summary><EvidenceList items={evidence}/></details>}
    </>}
    {(create||route.has("new")||(!active&&route.has("logs")))&&<Modal title="New conversation" description="Ask a question, report a problem, or select an existing incident." close={()=>{setCreate(false);if(route.has("new")||route.has("logs")){setUpload(false);go("copilot")}}}>
      <form className="form-grid" onSubmit={async e=>{e.preventDefault();const data=new FormData(e.currentTarget);const body=String(data.get('body')).trim();const incidentId=Number(data.get('incident'));if(!body&&!incidentId){notify('Enter an incident report or choose an existing incident.',true);return}await launch({body:body||undefined,incident_id:incidentId||undefined,asset_id:data.get('asset')||undefined})}}>
        <p className="muted">Try “How do I configure my VPN?” or “What is the status of my ticket?”</p><Field label="Message"><textarea name="body" rows={4} maxLength={4000} placeholder="My VPN keeps disconnecting every five minutes."/></Field>
        <Field label="Existing incident"><select name="incident" key={incidents.data?'ready':'loading'} defaultValue={route.get("incident")??""}><option value="">Create from report</option>{incidents.data?.map(x=><option value={x.id} key={x.id}>{num(x.id)} · {x.title}</option>)}</select></Field>
        <Field label="Affected device"><select name="asset"><option value="">Unknown or already assigned</option>{assets.data?.map(x=><option value={x.id} key={x.id}>{x.id} · {x.owner}</option>)}</select></Field>
        <footer className="actions end"><Button variant="primary" disabled={action.busy}>Send</Button></footer>
      </form>
    </Modal>}
    {(demo||route.has('demo'))&&<Modal title="Run a synthetic VPN demo" description="Each demo starts a new incident and uses its original pre-action telemetry." close={()=>{setDemo(false);if(route.has('demo'))go(id?'copilot?id='+id:'copilot')}}>
      <form className="form-grid" onSubmit={async e=>{e.preventDefault();await launch({demo:Number(new FormData(e.currentTarget).get('demo'))})}}>
        <Field label="Scenario"><select name="demo" required><option value="">Choose a scenario</option>{demos.data?.map(x=><option key={x.id} value={x.id}>{x.asset_id} · {x.title}</option>)}</select></Field>
        <footer className="actions end"><Button variant="primary" disabled={action.busy||demos.loading}>Start demo</Button></footer>
      </form>
    </Modal>}
    {upload&&active&&<Modal title="Attach a file" description="Attach incident telemetry or add a reference document to the knowledge base." close={()=>setUpload(false)}>
      <form className="form-grid" onSubmit={async e=>{e.preventDefault();const data=new FormData(e.currentTarget);if(attachmentKind==='logs')data.set('incident_id',String(active.incident_id));if(await action.run(()=>api('/'+attachmentKind,'POST',data),'File attached')){setUpload(false);if(route.has("logs"))go("copilot?id="+id);detail.reload();if(waiting)await command("investigate")}}}>
        <Field label="Attachment type"><select value={attachmentKind} onChange={e=>setAttachmentKind(e.target.value)}><option value="logs">Incident log</option><option value="documents">Knowledge document</option></select></Field>
        <Field label="File"><input key={attachmentKind} type="file" name="file" accept={attachmentKind==='logs'?'.csv,.json,.txt,.log':'.pdf,.docx,.txt,.md'} required/></Field>
        <footer className="actions end"><Button variant="primary" disabled={action.busy}>Attach</Button></footer>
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


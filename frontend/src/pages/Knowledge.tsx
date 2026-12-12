import { useEffect,useState } from 'react'
import { FileText, RefreshCw, Search, Upload } from 'lucide-react'
import { api,params } from '../api'
import { useAction,useQuery } from '../hooks'
import { Badge,Button,Card,Field,Heading,Modal,Select,State,Table,date } from '../components/ui'
import type { DocumentRow,Source } from '../types'
import type { Notify } from './Incidents'

export function Knowledge({notify,route,go}:{notify:Notify;route:URLSearchParams;go:(path:string)=>void}) {
  const list=useQuery<DocumentRow[]>('/documents')
  const [query,setQuery]=useState(''),[category,setCategory]=useState(''),[historical,setHistorical]=useState(false)
  const [hits,setHits]=useState<Source[]|null>(null),[upload,setUpload]=useState(route.has("upload")),[remove,setRemove]=useState(false)
  const [selected,setSelected]=useState<number|null>(null)
  const preview=useQuery<DocumentRow&{sections:{source:string;text:string}[]}>(selected?'/documents/'+selected:null)
  const action=useAction(notify)
  const pending=!!list.data?.some(doc=>doc.index_status==='Pending')
  useEffect(()=>{
    if(!pending)return
    const timer=window.setInterval(()=>{if(!document.hidden)list.reload()},4000)
    return ()=>clearInterval(timer)
  },[pending])
  return <><Heading title="Knowledge base" description="Manage troubleshooting documentation and search for cited passages.">
    <Button disabled={action.busy} onClick={async()=>{if(await action.run(()=>api('/knowledge/reindex','POST'),'Index rebuilt'))list.reload()}}><RefreshCw size={16}/> Reindex</Button>
    <Button variant="primary" onClick={()=>setUpload(true)}><Upload size={16}/> Upload document</Button>
  </Heading>
  <Card title="Semantic search"><form className="filters" onSubmit={async e=>{
    e.preventDefault()
    const found=await action.run(()=>api<Source[]>(historical?'/historical/search'+params({q:query}):'/knowledge/search'+params({q:query,category})))
    if(found)setHits(found)
  }}>
    <label className="search"><Search size={16}/><input aria-label="Semantic search query" placeholder="Search by symptoms or error code" required value={query} onChange={e=>setQuery(e.target.value)}/></label>
    <select aria-label="Search source" value={historical?'historical':'documents'} onChange={e=>{setHistorical(e.target.value==='historical');setHits(null)}}><option value="documents">Documents</option><option value="historical">Synthetic historical incidents</option></select>
    {!historical&&<Select placeholder="All categories" items={[...new Set(list.data?.map(x=>x.category))]} value={category} onChange={setCategory}/>}
    <Button variant="primary" disabled={action.busy}>{action.busy?'Working…':'Search'}</Button>
  </form>
  {hits&&(hits.length?<div className="result-list">{hits.map(hit=><article key={hit.citation} className="result"><div className="section-head"><strong>{hit.title}</strong><span className="mono">{hit.score.toFixed(3)}</span></div><small className="muted">{hit.citation}</small><p>{hit.text}</p></article>)}</div>:<State text="No passages match this filter."/>)}
  </Card>
  <Card title="Documents" action={<Button variant="ghost" onClick={list.reload}><RefreshCw size={14}/> Refresh</Button>}>
    {!list.data?<State loading={list.loading} error={list.error}/>:<Table headers={['Document','Category','Index status','Added']} rows={list.data.map(x=>[
      <button className="text-link" onClick={()=>setSelected(x.id)}><FileText size={15}/>{x.title}{x.synthetic&&<small className="muted">Synthetic</small>}</button>,x.category,<Badge>{x.index_status}</Badge>,date(x.created)])}/>}
  </Card>
  {upload&&<Modal title="Upload document" description="PDF, DOCX, TXT or Markdown. Larger text-based PDFs are supported within server limits." close={()=>{setUpload(false);if(route.has("upload"))go("knowledge")}}>
    <form className="form-grid" onSubmit={async e=>{e.preventDefault();const form=new FormData(e.currentTarget);if(await action.run(()=>api('/documents','POST',form),'Document imported')){setUpload(false);if(route.has("upload"))go("knowledge");list.reload()}}}>
      <Field label="Document"><input type="file" name="file" accept=".pdf,.docx,.txt,.md" required/></Field>
      <Field label="Category"><input name="category" required defaultValue="VPN"/></Field>
      <footer className="actions end"><Button variant="primary" disabled={action.busy}>{action.busy?'Importing…':'Import document'}</Button></footer>
    </form>
  </Modal>}
  {selected&&!remove&&<Modal title={preview.data?.title??'Document preview'} close={()=>setSelected(null)}>
    {!preview.data?<State loading={preview.loading} error={preview.error}/>:<div className="form-grid">{preview.data.sections.map((x,i)=><article className="result" key={i}><h3>{x.source}</h3><p>{x.text}</p></article>)}<footer className="actions end"><Button variant="danger" onClick={()=>setRemove(true)}>Delete document</Button></footer></div>}
  </Modal>}
  {selected&&remove&&<Modal title="Delete document?" description="The document and its passages will be removed from search." close={()=>setRemove(false)}><footer className="actions end"><Button onClick={()=>setRemove(false)}>Cancel</Button><Button variant="danger" disabled={action.busy} onClick={async()=>{if(await action.run(()=>api('/documents/'+selected,'DELETE'),'Document deleted')){setSelected(null);setRemove(false);setHits(null);list.reload()}}}>Delete</Button></footer></Modal>}
  </>
}


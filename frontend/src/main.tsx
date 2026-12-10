import { lazy,Suspense,useEffect,useState } from 'react'
import { createRoot } from 'react-dom/client'
import { CheckCircle2,CircleAlert,X } from 'lucide-react'
import { Layout,pages } from './layout'
import { Button,State } from './components/ui'
import { api } from './api'
import { useQuery } from './hooks'
import { Incidents } from './pages/Incidents'
import { Copilot } from './pages/Copilot'
import { Knowledge } from './pages/Knowledge'
import { Tickets } from './pages/Tickets'
import { Settings } from './pages/Settings'
import type { SettingsData } from './types'
import './style.css'

const Dashboard = lazy(() => import('./pages/Dashboard').then(module => ({default: module.Dashboard})))
const Logs = lazy(() => import('./pages/Logs').then(module => ({default: module.Logs})))

function App() {
  const [route,setRoute]=useState(location.hash.slice(1)||'dashboard')
  const [collapsed,setCollapsed]=useState(()=>window.matchMedia('(max-width: 760px)').matches)
  const [updated,setUpdated]=useState<SettingsData>()
  const [toast,setToast]=useState<{message:string;error:boolean}>()
  const query=useQuery<SettingsData>('/settings')
  const settings=updated??query.data
  const theme=settings?.theme??'light'
  const [rawPage,search]=route.split('?',2)
  const page=pages.some(x=>x.id===rawPage)?rawPage:'dashboard'
  const params=new URLSearchParams(search)
  function go(path:string) { location.hash=path;setRoute(path) }
  function notify(message:string,error=false) { setToast({message,error}) }
  useEffect(()=>{const onHash=()=>setRoute(location.hash.slice(1)||'dashboard');window.addEventListener('hashchange',onHash);return ()=>window.removeEventListener('hashchange',onHash)},[])
  useEffect(()=>{document.documentElement.dataset.theme=theme},[theme])
  useEffect(()=>{if(toast){const timer=window.setTimeout(()=>setToast(undefined),6000);return ()=>clearTimeout(timer)}},[toast])
  async function switchTheme(){
    if(!settings)return
    try{setUpdated(await api<SettingsData>('/settings','PUT',{...settings,theme:theme==='dark'?'light':'dark'}))}
    catch(error){notify(error instanceof Error?error.message:'Could not change theme',true)}
  }
  return <Layout page={page} collapsed={collapsed} toggle={()=>setCollapsed(!collapsed)} theme={theme} switchTheme={()=>void switchTheme()}>
    <Suspense fallback={<State loading/>}>
    {page==='dashboard'&&<Dashboard go={go}/>}
    {page==='incidents'&&<Incidents route={params} go={go} notify={notify}/>}
    {page==='copilot'&&<Copilot route={params} go={go} notify={notify}/>}
    {page==='knowledge'&&<Knowledge notify={notify}/>}
    {page==='logs'&&<Logs route={params} go={go} notify={notify}/>}
    {page==='tickets'&&<Tickets notify={notify} route={params} go={go}/>}
    {page==='settings'&&<Settings key={theme} data={settings} updated={setUpdated} notify={notify} error={query.error}/>}
    </Suspense>
    {toast&&<div className={'toast '+(toast.error?'error':'')} role={toast.error?'alert':'status'}>{toast.error?<CircleAlert size={18}/>:<CheckCircle2 size={18}/>}<span>{toast.message}</span><Button variant="ghost" onClick={()=>setToast(undefined)} aria-label="Dismiss notification"><X size={15}/></Button></div>}
  </Layout>
}

createRoot(document.getElementById('root')!).render(<App/>)


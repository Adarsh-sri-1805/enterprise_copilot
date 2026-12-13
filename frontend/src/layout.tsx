import { Activity,BookOpen,ChevronRight,ClipboardList,LayoutDashboard,MessagesSquare,Moon,PanelLeft,ScanLine,Settings,Sun,Ticket} from 'lucide-react'
import type {ReactNode} from 'react'
import { Button } from './components/ui'
import { API_BASE } from './api'

export const pages=[
  {id:'dashboard',name:'Dashboard',icon:LayoutDashboard},
  {id:'copilot',name:'AI Assistant',icon:MessagesSquare},
  {id:'incidents',name:'Incidents',icon:ClipboardList},
  {id:'knowledge',name:'Knowledge Base',icon:BookOpen},
  {id:'tickets',name:'Tickets',icon:Ticket},
  {id:'settings',name:'Settings',icon:Settings},
]
export function Layout({page,collapsed,toggle,theme,switchTheme,children}:{page:string;collapsed:boolean;toggle:()=>void;theme:string;switchTheme:()=>void;children:ReactNode}) {
  const current=pages.find(item=>item.id===page)??pages[0]
  return <div className={'layout '+(collapsed?'collapsed':'')}>
    <aside className="sidebar">
      <a href="#dashboard" className="brand" aria-label="Enterprise IT home"><span className="mark"><Activity size={20}/></span><span className="nav-label"><strong>Enterprise IT</strong><small>Incident Workbench</small></span></a>
      <nav aria-label="Main navigation">{pages.filter(item=>item.id!=='incidents').map(({id,name,icon:Icon})=><a key={id} href={'#'+id} title={name} aria-current={current.id===id?'page':undefined}><Icon size={18}/><span className="nav-label">{name}</span></a>)}</nav>
      <div className="sidebar-footer"><span className="status-dot"/> <span className="nav-label" title={'Build '+__APP_BUILD__}>{API_BASE?'Hosted workspace':'Local workspace'} · {__APP_BUILD__}</span></div>
    </aside>
    <div className="workspace">
      <header className="topbar"><div className="crumbs"><Button variant="ghost" onClick={toggle} aria-label="Toggle sidebar"><PanelLeft size={18}/></Button><span className="top-divider"/><span className="muted crumb-root">Operations</span><ChevronRight size={14} className="muted"/><strong>{current.name}</strong></div>
        <Button variant="ghost" onClick={switchTheme} aria-label={theme==='dark'?'Use light theme':'Use dark theme'}>{theme==='dark'?<Sun size={18}/>:<Moon size={18}/>}</Button>
      </header>
      <main>{children}</main>
    </div>
  </div>
}


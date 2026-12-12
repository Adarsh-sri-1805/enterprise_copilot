import { useEffect,useState } from 'react'
import { LogIn } from 'lucide-react'
import { AUTH_REQUIRED_EVENT,signIn } from '../api'
import { Button,Field,Modal,State } from './ui'

// Shown when the backend has APP_PASSWORD set and a request is rejected. The token is kept for this browser tab.
export function SignIn() {
  const [open,setOpen]=useState(false),[password,setPassword]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false)
  useEffect(()=>{
    const show=()=>setOpen(true)
    window.addEventListener(AUTH_REQUIRED_EVENT,show)
    return ()=>window.removeEventListener(AUTH_REQUIRED_EVENT,show)
  },[])
  if(!open)return null
  return <Modal title="Sign in" description="This workbench is protected. Enter the access password configured on the backend." close={()=>setOpen(false)}>
    <form className="form-grid" onSubmit={async event=>{
      event.preventDefault();setBusy(true);setError('')
      try { await signIn(password); location.reload() }
      catch(failure) { setError(failure instanceof Error?failure.message:'Sign-in failed.') }
      finally { setBusy(false) }
    }}>
      <Field label="Password"><input type="password" autoComplete="current-password" value={password} onChange={event=>setPassword(event.target.value)} required autoFocus/></Field>
      {error&&<State error={error}/>}
      <div className="actions end"><Button variant="primary" disabled={busy||!password}><LogIn size={15}/> Sign in</Button></div>
    </form>
  </Modal>
}

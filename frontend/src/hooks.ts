import { useEffect,useState } from 'react'
import { api } from './api'

export function useQuery<T>(path:string|null) {
  const [result,setResult]=useState<{path:string; data?:T; error?:string}>()
  const [version,refresh]=useState(0)
  useEffect(()=>{
    if(!path)return
    let active=true
    api<T>(path).then(data=>{if(active)setResult({path,data})})
      .catch((error:Error)=>{if(active)setResult({path,error:error.message})})
    return ()=>{active=false}
  },[path,version])
  const current=result?.path===path?result:undefined
  return {...current,loading:!!path&&!current,reload:()=>refresh(v=>v+1)}
}

export function useAction(notify:(message:string,error?:boolean)=>void) {
  const [busy,setBusy]=useState(false)
  async function run<T>(action:()=>Promise<T>,success?:string) {
    setBusy(true)
    try {
      const result=await action()
      if(success)notify(success)
      return result
    } catch(error) {
      notify(error instanceof Error?error.message:'Request failed.',true)
    } finally {
      setBusy(false)
    }
  }
  return {busy,run}
}


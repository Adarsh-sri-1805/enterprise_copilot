// Backend origin. Empty (default) means the API is served from the same origin under /api, which is how the
// Vite dev proxy and single-container hosting work. Set VITE_API_URL (e.g. https://my-api.onrender.com) when the
// frontend is hosted separately, for example on Vercel.
export const API_BASE=String(import.meta.env.VITE_API_URL??'').trim().replace(/\/+$/,'')
export const AUTH_REQUIRED_EVENT='copilot:auth-required'
const TOKEN_KEY='copilot-access-token'

export function accessToken() {
  try { return sessionStorage.getItem(TOKEN_KEY) } catch { return null }
}

function saveToken(token:string|null) {
  try { if(token)sessionStorage.setItem(TOKEN_KEY,token); else sessionStorage.removeItem(TOKEN_KEY) } catch { /* storage disabled */ }
}

// Full URL for an API path. withToken adds the access token as a query parameter for requests that cannot send
// headers: EventSource streams and plain download links.
export function apiUrl(path:string,{withToken=false}:{withToken?:boolean}={}) {
  const url=API_BASE+'/api'+path
  const token=withToken?accessToken():null
  return token?url+(url.includes('?')?'&':'?')+'access_token='+encodeURIComponent(token):url
}

export async function api<T>(path:string,method='GET',body?:unknown):Promise<T> {
  const form=body instanceof FormData
  const headers:Record<string,string>={}
  if(body!==undefined&&!form)headers['Content-Type']='application/json'
  const token=accessToken()
  if(token)headers.Authorization='Bearer '+token
  let response:Response
  try {
    response=await fetch(apiUrl(path),{method,headers,body:body===undefined?undefined:form?body:JSON.stringify(body)})
  } catch {
    throw new Error(API_BASE?'Unable to reach the workbench API. The backend may be starting up; retry in a minute.':'Unable to reach the workbench API.')
  }
  const content=await response.json().catch(()=>null)
  if(response.status===401&&path!=='/auth/token') {
    saveToken(null)
    window.dispatchEvent(new Event(AUTH_REQUIRED_EVENT))
    throw new Error('Sign in to continue.')
  }
  if(!response.ok) {
    const detail=content?.detail
    throw new Error(typeof detail==='string'?detail:Array.isArray(detail)?detail.map((item:{msg:string})=>item.msg).join('. '):'Unable to reach the workbench API.')
  }
  return content as T
}

export async function signIn(password:string) {
  const result=await api<{token:string|null}>('/auth/token','POST',{password})
  saveToken(result.token)
}

export function params(values:Record<string,string|number>) {
  return '?' + new URLSearchParams(Object.entries(values).map(([key,value])=>[key,String(value)]))
}

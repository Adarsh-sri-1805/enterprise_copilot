export async function api<T>(path:string,method='GET',body?:unknown):Promise<T> {
  const form=body instanceof FormData
  const response=await fetch('/api'+path,{method,headers:body===undefined||form?undefined:{'Content-Type':'application/json'},
    body:body===undefined?undefined:form?body:JSON.stringify(body)})
  const content=await response.json().catch(()=>null)
  if(!response.ok) {
    const detail=content?.detail
    throw new Error(typeof detail==='string'?detail:Array.isArray(detail)?detail.map((item:{msg:string})=>item.msg).join('. '):'Unable to reach the workbench API.')
  }
  return content as T
}

export function params(values:Record<string,string|number>) {
  return '?' + new URLSearchParams(Object.entries(values).map(([key,value])=>[key,String(value)]))
}


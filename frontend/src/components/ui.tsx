import type { ButtonHTMLAttributes, ReactNode } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { cva } from 'class-variance-authority'
import { LoaderCircle, X } from 'lucide-react'

import { cn } from '@/lib/utils'
const buttonVariants=cva('button focus-visible:ring-2 focus-visible:ring-blue-500 disabled:opacity-60',{
  variants:{variant:{primary:'button-primary',outline:'button-outline',ghost:'button-ghost',danger:'button-danger'}},
  defaultVariants:{variant:'outline'},
})
export function Button({variant,className,...props}:ButtonHTMLAttributes<HTMLButtonElement>&{variant?:'primary'|'outline'|'ghost'|'danger'}) {
  return <button className={cn(buttonVariants({variant}),className)} {...props}/>
}
export function Modal({title,description,close,children}:{title:string;description?:string;close:()=>void;children:ReactNode}) {
  return <Dialog.Root open onOpenChange={open=>{if(!open)close()}}>
    <Dialog.Portal><Dialog.Overlay className="modal-overlay"/><Dialog.Content className="modal">
      <header className="section-head"><Dialog.Title>{title}</Dialog.Title><Dialog.Close asChild><Button variant="ghost" aria-label="Close dialog"><X size={17}/></Button></Dialog.Close></header>
      <Dialog.Description className={description?'muted modal-description':'sr-only'}>{description??title}</Dialog.Description>
      {children}
    </Dialog.Content></Dialog.Portal>
  </Dialog.Root>
}
export function Card({title,action,children,className}:{title?:string;action?:ReactNode;children:ReactNode;className?:string}) {
  return <section className={cn('card',className)}>{title&&<header className="section-head"><h2>{title}</h2>{action}</header>}{children}</section>
}
export function Heading({title,description,children}:{title:string;description:string;children?:ReactNode}) {
  return <header className="page-heading"><div><h1>{title}</h1><p>{description}</p></div><div className="actions">{children}</div></header>
}
export function Badge({children}:{children:string}) {
  return <span className={'badge '+children.toLowerCase().replaceAll(' ','-')}><i/>{children}</span>
}
export function State({loading,error,text='Nothing to display.'}:{loading?:boolean;error?:string;text?:string}) {
  return <div className={cn('empty',error&&'error')} role={error?'alert':undefined}>{loading?<><LoaderCircle size={17} className="animate-spin"/> Loading…</>:error||text}</div>
}
export function Table({headers,rows}:{headers:string[];rows:ReactNode[][]}) {
  if(!rows.length)return <State text="No matching records."/>
  return <div className="table-scroll"><table><thead><tr>{headers.map(header=><th key={header}>{header}</th>)}</tr></thead>
    <tbody>{rows.map((row,index)=><tr key={index}>{row.map((cell,i)=><td key={i}>{cell}</td>)}</tr>)}</tbody></table></div>
}
export function Field({label,children}:{label:string;children:ReactNode}) {return <label className="field"><span>{label}</span>{children}</label>}
export function Select({items,value,onChange,placeholder}:{items:string[];value:string;onChange:(value:string)=>void;placeholder?:string}) {
  return <select value={value} onChange={e=>onChange(e.target.value)} aria-label={placeholder}>
    {placeholder&&<option value="">{placeholder}</option>}{items.map(item=><option key={item}>{item}</option>)}
  </select>
}
export const statuses=['Open','Investigating','Awaiting Confirmation','Resolved','Escalated']
export const severities=['Low','Medium','High','Critical']
export const num=(id:number,prefix='INC')=>prefix+'-'+String(id).padStart(4,'0')
export const date=(value:string)=>new Date(value).toLocaleDateString(undefined,{month:'short',day:'numeric',year:'numeric'})


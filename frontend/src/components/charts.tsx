import { Area,AreaChart,Bar,BarChart,CartesianGrid,ResponsiveContainer,Tooltip,XAxis,YAxis } from 'recharts'
import type {Point} from '../types'
import {State} from './ui'

export function Trend({data,area=false,name='Count',fractional=false}:{data:Point[];area?:boolean;name?:string;fractional?:boolean}) {
  if(!data.length)return <State text="No events in this view."/>
  const axis={fontSize:11,fill:'var(--muted)'}
  const short=(value:string)=>value.length===10&&/^\d{4}-/.test(value)?value.slice(5):value.length===16&&value.includes('T')?value.slice(11):value
  return <div className="chart" role="img" aria-label={area?'Time series chart':'Distribution chart'}><ResponsiveContainer width="100%" height="100%" minWidth={0} minHeight={1}>
    {area?<AreaChart data={data} margin={{top:12,left:-25,right:16,bottom:2}}>
      <CartesianGrid stroke="var(--line)" vertical={false}/><XAxis dataKey="label" tickFormatter={short} tick={axis} tickLine={false} axisLine={false} minTickGap={14}/>
      <YAxis allowDecimals={fractional} tick={axis} tickLine={false} axisLine={false}/><Tooltip contentStyle={{background:'var(--surface)',borderColor:'var(--line)',color:'var(--text)'}}/>
      <Area type="monotone" dataKey="count" name={name} stroke="var(--accent)" strokeWidth={2} fill="var(--accent-soft)" isAnimationActive={false}/>
    </AreaChart>:<BarChart data={data} layout="vertical" margin={{top:5,left:12,right:23,bottom:5}}>
      <CartesianGrid stroke="var(--line)" horizontal={false}/><XAxis type="number" allowDecimals={fractional} tick={axis} tickLine={false} axisLine={false}/>
      <YAxis type="category" dataKey="label" width={90} tick={axis} tickLine={false} axisLine={false}/><Tooltip contentStyle={{background:'var(--surface)',borderColor:'var(--line)',color:'var(--text)'}}/>
      <Bar dataKey="count" name={name} fill="var(--accent)" barSize={20} radius={[0,3,3,0]} isAnimationActive={false}/>
    </BarChart>}
  </ResponsiveContainer></div>
}


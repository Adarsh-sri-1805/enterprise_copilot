import type { Investigation,Run } from './investigation'
export type Asset = {id:string; owner:string; os:string; client:string; profile:string}
export type Activity = {id:number; created:string; incident_id:number|null; event:string}
export type Evidence = {id:string; kind:string; source:string; timestamp:string; relevance:number; content:Record<string,unknown>}
export type Incident = {id:number; title:string; description:string; category:string; status:string; severity:string; asset_id:string|null; occurred:string|null; created:string; synthetic:boolean}
export type IncidentDetail = Incident & {asset:Asset|null; history:Activity[]; evidence:Evidence[]; logs:LogFile[]; investigations:Investigation[]}
export type Point={label:string; count:number}
export type DashboardData={total:number; statuses:Record<string,number>; resolution_rate:number; categories:Point[]; trends:Point[]; recent:Incident[]; activity:Activity[]; investigations:{id:number; conversation_id:number; incident_id:number; state:string; created:string}[]; tickets:Ticket[]}
export type LogFile={id:number; name:string; incident_id:number|null; synthetic:boolean; created:string}
export type EventRow={id:number; timestamp:string; asset_id:string; level:string; event:string; code:string; connection:string; message:string}
export type LogDetail={file:LogFile; assets:string[]; levels:string[]; total:number; errors:Point[]; timeline:Point[]; patterns:Point[]; events:EventRow[]; connection_events:number}
export type DocumentRow={id:number; title:string; category:string; created:string; synthetic:boolean; index_status:string}
export type Source={id:number; title:string; source:string; citation:string; score:number; text:string; resolution?:string}
export type Conversation={id:number; incident_id:number; title:string; created:string}
export type ConversationDetail=Conversation & {run:Run|null; context:IncidentDetail; messages:{id:number; created:string; role:string; body:string}[]; timeline:{id:number;state:string;created:string}[]; hypotheses:Output[]; diagnostics:Output[]; resolutions:Output[]}
export type Output={id:number; payload:Record<string,unknown>}
export type Ticket={id:number; simulated?:boolean; incident_id:number; severity:string; description:string; status:string; created:string; team:string; summary:string}
export type SettingsData={provider:string; model:string; top_k:number; chunk_size:number; overlap:number; theme:'light'|'dark'; configured:Record<string,boolean>; embedding_model:string}


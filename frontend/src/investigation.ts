import type { Output } from './types'

export type Proposal = {
  id:number; recommendation:string; reason:string; prerequisites:string[]; steps:string[];
  supporting_evidence:string[]; expected_outcome:string; requires_confirmation:boolean;
  disposition:string; next_steps:string[]
}
export type TicketDraft = {
  status:'draft'|'failed'; source:'generated'|'fallback'|'none'; reason:'needs_details'|'needs_logs'; notice:string;
  title?:string; description?:string; category?:string; priority?:string; affected_system?:string; device?:string;
  observed_symptoms?:string[]; available_evidence?:string[]; missing_information?:string[];
  troubleshooting_attempts?:string[]; recommended_next_steps?:string[]; created?:string
}
export type Run = {
  id:number; conversation_id?:number; busy:boolean; cancel_requested:boolean; state:string; error:string|null;
  proposal:Proposal|null; approval:{kind:string;proposal_id:number;timestamp:string}|null;
  verification:{result:string;detail:string;simulated:boolean;evidence_ids:string[]}|null;
  ticket_id:number|null; question:string|null; summary:string|null; retry_mode:string|null;
  ticket_draft?:TicketDraft|null;
  intake:{service:string;category:string;severity:string;symptoms:string[];device_details:string[];error_messages:string[];missing_information:string[]}|null
}
export type Stage = {id:number; investigation_id:number; agent:string; label:string; detail:string; created:string}
export type Investigation = Run & {stages:Stage[]; hypotheses:Output[]; diagnostics:Output[]; resolutions:Output[]}
export type Snapshot = {run:Run|null; stages:Pick<Stage,"id"|"label">[]}
export type Demo = {id:number; title:string; description:string; asset_id:string}


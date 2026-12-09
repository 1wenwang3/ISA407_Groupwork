import type { PageStateProbeResult } from '../adapters/bilibili/contextTypes';

export const MSG_REGISTER_BANGUMI_CONTEXT = 'spoiler-guard:register-bangumi-context';
export const MSG_REQUEST_RECENT_CID = 'spoiler-guard:request-recent-cid';
export const MSG_CID_CANDIDATE = 'spoiler-guard:cid-candidate';
export const MSG_REQUEST_PAGE_STATE = 'spoiler-guard:request-page-state';

export interface RegisterBangumiContextMessage {
  type: typeof MSG_REGISTER_BANGUMI_CONTEXT;
  epId: string | null;
}

export interface RequestRecentCidMessage {
  type: typeof MSG_REQUEST_RECENT_CID;
  epId: string;
}

export interface NetworkCidCandidatePayload {
  epId: string | null;
  cid: string;
  aid: string | null;
  source: 'network_observed';
  requestedAt: number;
  path: string;
}

export interface CidCandidateMessage {
  type: typeof MSG_CID_CANDIDATE;
  candidate: NetworkCidCandidatePayload;
}

export interface RequestPageStateMessage {
  type: typeof MSG_REQUEST_PAGE_STATE;
  epId: string;
}

export type PageStateResponse = PageStateProbeResult;

export function isMessageOfType<T extends { type: string }>(
  value: unknown,
  type: T['type'],
): value is T {
  return typeof value === 'object' && value !== null && (value as { type?: unknown }).type === type;
}

export type BilibiliPlatform = 'bilibili';

export type BilibiliPageKind = 'bangumi' | 'unsupported';

export type ContextStatus = 'unsupported_page' | 'pending' | 'unavailable' | 'ready';

export type CidSource = 'page_state' | 'network_observed';

export type AidSource = CidSource | null;

export interface BilibiliVideoContext {
  platform: BilibiliPlatform;
  kind: BilibiliPageKind;
  epId: string | null;
  aid: string | null;
  cid: string | null;
  currentTimeMs: number;
  durationMs: number | null;
  paused: boolean;
  readyState: number;
  progressReadable: boolean;
  videoAttached: boolean;
  contextStatus: ContextStatus;
  cidSource: CidSource | null;
  aidSource: AidSource;
  reason: string;
  contextGeneration: number;
  videoGeneration: number;
  updatedAt: number;
}

export interface VideoState {
  currentTimeMs: number;
  durationMs: number | null;
  paused: boolean;
  readyState: number;
  progressReadable: boolean;
}

export interface CidCandidate {
  epId: string | null;
  cid: string;
  aid: string | null;
  source: CidSource;
  requestedAt: number;
  path?: string;
  pageStateAmbiguous?: boolean;
}

export interface PageStateProbeResult {
  found: boolean;
  cid?: string;
  aid?: string | null;
  reason?: string;
}

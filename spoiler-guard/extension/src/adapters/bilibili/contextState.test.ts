import { describe, expect, it } from 'vitest';
import {
  applyCidCandidate,
  applyVideoState,
  createInitialContext,
  markCidUnavailable,
  markVideoDetached,
  normalizeId,
} from './contextState';
import type { BilibiliVideoContext, CidCandidate, VideoState } from './contextTypes';

const NOW = 1_700_000_000_000;

function readyContext(): BilibiliVideoContext {
  const initial = createInitialContext('204577', 1, 1, NOW);
  const videoState: VideoState = {
    currentTimeMs: 1_881_750,
    durationMs: 3_533_000,
    paused: false,
    readyState: 4,
    progressReadable: true,
  };
  return applyVideoState(initial, videoState, NOW);
}

function candidate(overrides: Partial<CidCandidate> = {}): CidCandidate {
  return {
    epId: '204577',
    cid: '36003632',
    aid: '21818385',
    source: 'network_observed',
    requestedAt: NOW,
    path: '/pbp/data',
    ...overrides,
  };
}

describe('context state helpers', () => {
  it('creates unsupported context without ep id', () => {
    const context = createInitialContext(null, 0, 0, NOW);
    expect(context.kind).toBe('unsupported');
    expect(context.contextStatus).toBe('unsupported_page');
  });

  it('creates pending context for bangumi ep', () => {
    const context = createInitialContext('204577', 1, 1, NOW);
    expect(context.kind).toBe('bangumi');
    expect(context.epId).toBe('204577');
    expect(context.contextStatus).toBe('pending');
  });

  it('converts playback state to milliseconds', () => {
    const context = readyContext();
    expect(context.currentTimeMs).toBe(1_881_750);
    expect(context.durationMs).toBe(3_533_000);
    expect(context.paused).toBe(false);
    expect(context.readyState).toBe(4);
    expect(context.progressReadable).toBe(true);
  });

  it('accepts a verified network candidate and marks context ready', () => {
    const result = applyCidCandidate(readyContext(), candidate(), NOW);
    expect(result.accepted).toBe(true);
    expect(result.context.cid).toBe('36003632');
    expect(result.context.aid).toBe('21818385');
    expect(result.context.cidSource).toBe('network_observed');
    expect(result.context.contextStatus).toBe('ready');
  });

  it('accepts a page-state candidate', () => {
    const result = applyCidCandidate(
      readyContext(),
      candidate({ source: 'page_state', path: undefined }),
      NOW,
    );
    expect(result.accepted).toBe(true);
    expect(result.context.cidSource).toBe('page_state');
  });

  it('rejects candidates for a different ep', () => {
    const result = applyCidCandidate(readyContext(), candidate({ epId: '999999' }), NOW);
    expect(result.accepted).toBe(false);
    expect(result.reason).toBe('ep_mismatch');
  });

  it('rejects network candidates before video is ready', () => {
    const initial = createInitialContext('204577', 1, 1, NOW);
    const notReady = applyVideoState(
      initial,
      {
        currentTimeMs: 0,
        durationMs: null,
        paused: true,
        readyState: 1,
        progressReadable: false,
      },
      NOW,
    );
    const result = applyCidCandidate(notReady, candidate(), NOW);
    expect(result.accepted).toBe(false);
    expect(result.reason).toBe('video_not_ready');
  });

  it('rejects ambiguous page-state candidates', () => {
    const result = applyCidCandidate(
      readyContext(),
      candidate({ source: 'page_state', pageStateAmbiguous: true }),
      NOW,
    );
    expect(result.accepted).toBe(false);
    expect(result.reason).toBe('ambiguous_page_state');
  });

  it('rejects conflicting cid in the same context', () => {
    const withCid = applyCidCandidate(readyContext(), candidate(), NOW).context;
    const conflict = applyCidCandidate(
      withCid,
      candidate({ cid: '99999999', source: 'page_state' }),
      NOW,
    );
    expect(conflict.accepted).toBe(false);
    expect(conflict.reason).toBe('cid_conflict');
  });

  it('marks unavailable when no reliable cid was found', () => {
    const unavailable = markCidUnavailable(readyContext(), 'no verified cid', NOW);
    expect(unavailable.contextStatus).toBe('unavailable');
    expect(unavailable.cid).toBeNull();
  });

  it('clears cid and aid when video is detached', () => {
    const withCid = applyCidCandidate(readyContext(), candidate(), NOW).context;
    const detached = markVideoDetached(withCid, 2, NOW);
    expect(detached.cid).toBeNull();
    expect(detached.aid).toBeNull();
    expect(detached.videoGeneration).toBe(2);
    expect(detached.videoAttached).toBe(false);
  });

  it('normalizes numeric ids only', () => {
    expect(normalizeId('204577')).toBe('204577');
    expect(normalizeId(36003632)).toBe('36003632');
    expect(normalizeId('abc')).toBeNull();
  });
});

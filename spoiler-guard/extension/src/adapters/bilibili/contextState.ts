import type {
  BilibiliVideoContext,
  CidCandidate,
  VideoState,
} from './contextTypes';

const NUMERIC_ID = /^\d{1,15}$/;

export function isValidNumericId(value: unknown): value is string {
  return typeof value === 'string' && NUMERIC_ID.test(value);
}

export function normalizeId(value: unknown): string | null {
  if (typeof value === 'number' && Number.isFinite(value)) {
    return String(Math.trunc(value));
  }
  if (typeof value === 'string' && NUMERIC_ID.test(value.trim())) {
    return value.trim();
  }
  return null;
}

export function createInitialContext(
  epId: string | null,
  contextGeneration: number,
  videoGeneration: number,
  now: number,
): BilibiliVideoContext {
  const kind = epId ? 'bangumi' : 'unsupported';
  return {
    platform: 'bilibili',
    kind,
    epId,
    aid: null,
    cid: null,
    currentTimeMs: 0,
    durationMs: null,
    paused: true,
    readyState: 0,
    progressReadable: false,
    videoAttached: false,
    contextStatus: epId ? 'pending' : 'unsupported_page',
    cidSource: null,
    aidSource: null,
    reason: epId ? '等待当前播放信息与可信 CID 来源' : '当前页面不是 bangumi ep 播放页',
    contextGeneration,
    videoGeneration,
    updatedAt: now,
  };
}

export function applyVideoState(
  context: BilibiliVideoContext,
  state: VideoState,
  now: number,
): BilibiliVideoContext {
  const next: BilibiliVideoContext = {
    ...context,
    currentTimeMs: state.currentTimeMs,
    durationMs: state.durationMs,
    paused: state.paused,
    readyState: state.readyState,
    progressReadable: state.progressReadable,
    videoAttached: true,
    updatedAt: now,
  };

  if (!next.cid) {
    next.contextStatus = next.epId ? 'pending' : 'unsupported_page';
    if (next.epId) {
      next.reason = state.progressReadable
        ? '播放信息已就绪，等待可信 CID 来源'
        : '已绑定 video，等待播放信息就绪';
    }
  }

  return next;
}

export function markVideoDetached(
  context: BilibiliVideoContext,
  videoGeneration: number,
  now: number,
): BilibiliVideoContext {
  return {
    ...context,
    videoAttached: false,
    currentTimeMs: 0,
    durationMs: null,
    paused: true,
    readyState: 0,
    progressReadable: false,
    cid: null,
    aid: null,
    cidSource: null,
    aidSource: null,
    contextStatus: context.epId ? 'pending' : 'unsupported_page',
    reason: context.epId ? 'video 已卸载或替换，等待重新绑定' : '当前页面不是 bangumi ep 播放页',
    videoGeneration,
    updatedAt: now,
  };
}

export function applyCidCandidate(
  context: BilibiliVideoContext,
  candidate: CidCandidate,
  now: number,
): { context: BilibiliVideoContext; accepted: boolean; reason?: string } {
  if (!context.epId || context.kind !== 'bangumi') {
    return { context, accepted: false, reason: 'not_bangumi_context' };
  }
  if (candidate.epId !== null && candidate.epId !== context.epId) {
    return { context, accepted: false, reason: 'ep_mismatch' };
  }
  if (!isValidNumericId(candidate.cid)) {
    return { context, accepted: false, reason: 'invalid_cid' };
  }
  if (candidate.aid !== null && !isValidNumericId(candidate.aid)) {
    return { context, accepted: false, reason: 'invalid_aid' };
  }
  if (!context.videoAttached) {
    return { context, accepted: false, reason: 'video_not_attached' };
  }
  if (candidate.source === 'network_observed' && !context.progressReadable) {
    return { context, accepted: false, reason: 'video_not_ready' };
  }
  if (candidate.pageStateAmbiguous) {
    return { context, accepted: false, reason: 'ambiguous_page_state' };
  }
  if (context.aid && candidate.aid && context.aid !== candidate.aid) {
    return { context, accepted: false, reason: 'aid_mismatch' };
  }
  if (context.cid && context.cid !== candidate.cid) {
    return { context, accepted: false, reason: 'cid_conflict' };
  }

  const acceptedAid = context.aid ?? candidate.aid;
  return {
    context: {
      ...context,
      cid: candidate.cid,
      aid: acceptedAid,
      cidSource: candidate.source,
      aidSource: acceptedAid ? candidate.source : null,
      contextStatus: 'ready',
      reason:
        candidate.source === 'network_observed'
          ? 'CID 来自当前播放页同源 Network 请求，并与当前 ep/播放状态关联验证'
          : 'CID 来自页面状态中当前 ep 对应条目',
      updatedAt: now,
    },
    accepted: true,
  };
}

export function markCidUnavailable(
  context: BilibiliVideoContext,
  reason: string,
  now: number,
): BilibiliVideoContext {
  if (!context.epId || context.cid) {
    return context;
  }
  return {
    ...context,
    contextStatus: 'unavailable',
    reason,
    updatedAt: now,
  };
}

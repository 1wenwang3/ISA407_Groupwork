import { postBatchDetection } from '../src/core/backendClient';
import { isDetectionBatchMessage, type DetectionBatchResponse } from '../src/shared/detectionProtocol';
import { getBackendUrl, getLocalToken } from '../src/shared/settings';
import {
  MSG_CID_CANDIDATE,
  MSG_REGISTER_BANGUMI_CONTEXT,
  MSG_REQUEST_PAGE_STATE,
  MSG_REQUEST_RECENT_CID,
  type NetworkCidCandidatePayload,
  type RegisterBangumiContextMessage,
  type RequestPageStateMessage,
} from '../src/shared/messages';

const tabEpisodeMap = new Map<number, string | null>();
const recentCandidatesByTab = new Map<number, NetworkCidCandidatePayload[]>();

const RECENT_CANDIDATE_TTL_MS = 120_000;
const MAX_RECENT_CANDIDATES = 20;

function numericString(value: string | null | undefined): string | null {
  if (!value || !/^\d{1,15}$/.test(value)) return null;
  return value;
}

function isRelevantCidRequestPath(pathname: string): boolean {
  return pathname === '/pbp/data' || pathname.endsWith('/pbp/data') || pathname.includes('/playurl');
}

function rememberCandidate(tabId: number, candidate: NetworkCidCandidatePayload): void {
  const now = Date.now();
  const existing = (recentCandidatesByTab.get(tabId) ?? []).filter(
    (item) => now - item.requestedAt <= RECENT_CANDIDATE_TTL_MS,
  );
  existing.push(candidate);
  recentCandidatesByTab.set(tabId, existing.slice(-MAX_RECENT_CANDIDATES));
}

function scanPageStateForEpisode(epId: string) {
  const matches: Array<{ cid: string; aid: string | null }> = [];
  const seen = new WeakSet<object>();

  const normalize = (value: unknown): string | null => {
    if (typeof value === 'number' && Number.isFinite(value)) return String(Math.trunc(value));
    if (typeof value === 'string' && /^\d{1,15}$/.test(value.trim())) return value.trim();
    return null;
  };

  const visit = (value: unknown, depth: number): void => {
    if (depth > 12 || value === null || typeof value !== 'object') return;
    const object = value as Record<string, unknown>;
    if (seen.has(object)) return;
    seen.add(object);

    const episodeId =
      normalize(object.ep_id) ??
      normalize(object.epId) ??
      normalize(object.episodeId);

    if (episodeId === epId) {
      const cid = normalize(object.cid) ?? normalize(object.videoCid);
      const aid = normalize(object.aid) ?? normalize(object.avid) ?? normalize(object.av_id);
      if (cid) {
        matches.push({ cid, aid });
      }
    }

    for (const key of Object.keys(object)) {
      try {
        visit(object[key], depth + 1);
      } catch {
        // Ignore getters that throw while scanning page state.
      }
    }
  };

  const root = globalThis as unknown as Record<string, unknown>;
  const roots = [root.__INITIAL_STATE__, root.__BILI_PLAYER__, root.playinfo, root.__playinfo__];
  for (const item of roots) {
    visit(item, 0);
  }

  if (matches.length === 0) {
    return { found: false, reason: 'no_matching_episode_in_page_state' };
  }

  const cids = new Set(matches.map((m) => m.cid));
  if (cids.size !== 1) {
    return { found: false, reason: 'ambiguous_cid_in_page_state' };
  }

  const aids = new Set(matches.map((m) => m.aid).filter((aid): aid is string => Boolean(aid)));
  if (aids.size > 1) {
    return { found: false, reason: 'ambiguous_aid_in_page_state' };
  }

  return {
    found: true,
    cid: [...cids][0],
    aid: aids.size === 1 ? [...aids][0] : null,
  };
}

export default defineBackground(() => {
  console.log('[spoiler-guard] background ready (T1-A context)');

  browser.runtime.onMessage.addListener((message: unknown, sender) => {
    if (isDetectionBatchMessage(message)) {
      return (async (): Promise<DetectionBatchResponse> => {
        const token = await getLocalToken();
        if (!token) {
          console.debug('[spoiler-guard][background] detection batch skipped: missing token', {
            count: message.payload.items.length,
          });
          return {
            ok: false,
            error: 'Local token not configured',
            retryable: false,
          };
        }

        try {
          const baseUrl = await getBackendUrl();
          const response = await postBatchDetection(
            {
              items: message.payload.items,
              // 秒级进度判定必需：没有集号后端只能返回 pending。
              episode_no: message.payload.episode_no ?? null,
            },
            { baseUrl, token, timeoutMs: 10_000 },
          );
          console.debug('[spoiler-guard][background] detection batch ok', {
            count: message.payload.items.length,
            processed: response.processed_count,
            pending: response.pending_count,
          });
          return { ok: true, response };
        } catch (error) {
          const retryable =
            typeof error === 'object' &&
            error !== null &&
            'retryable' in error &&
            Boolean((error as { retryable?: unknown }).retryable);
          const status =
            typeof error === 'object' &&
            error !== null &&
            'status' in error &&
            typeof (error as { status?: unknown }).status === 'number'
              ? ((error as { status: number }).status as number)
              : undefined;

          console.debug('[spoiler-guard][background] detection batch failed', {
            count: message.payload.items.length,
            status: status ?? null,
            retryable,
          });
          return {
            ok: false,
            error: error instanceof Error ? error.message : 'Detection request failed',
            status,
            retryable,
          };
        }
      })();
    }

    if (
      typeof message === 'object' &&
      message !== null &&
      (message as { type?: unknown }).type === MSG_REGISTER_BANGUMI_CONTEXT
    ) {
      const typed = message as RegisterBangumiContextMessage;
      const tabId = sender.tab?.id;
      if (typeof tabId === 'number') {
        tabEpisodeMap.set(tabId, typed.epId);
      }
      return Promise.resolve({ ok: true });
    }

    if (
      typeof message === 'object' &&
      message !== null &&
      (message as { type?: unknown }).type === MSG_REQUEST_RECENT_CID
    ) {
      const tabId = sender.tab?.id;
      const candidates = typeof tabId === 'number' ? recentCandidatesByTab.get(tabId) ?? [] : [];
      return Promise.resolve({ candidates });
    }

    if (
      typeof message === 'object' &&
      message !== null &&
      (message as { type?: unknown }).type === MSG_REQUEST_PAGE_STATE
    ) {
      const typed = message as RequestPageStateMessage;
      const tabId = sender.tab?.id;
      if (typeof tabId !== 'number') {
        return Promise.resolve({ found: false, reason: 'no_tab_id' });
      }

      return browser.scripting
        .executeScript({
          target: { tabId },
          world: 'MAIN',
          func: scanPageStateForEpisode,
          args: [typed.epId],
        })
        .then((results) => {
          const result = results?.[0]?.result;
          return (result ?? { found: false, reason: 'empty_page_state_probe' }) as {
            found: boolean;
            cid?: string;
            aid?: string | null;
            reason?: string;
          };
        })
        .catch(() => ({ found: false, reason: 'page_state_probe_failed' }));
    }

    return undefined;
  });

  browser.webRequest.onBeforeRequest.addListener(
    (details): undefined => {
      if (typeof details.tabId !== 'number' || details.tabId < 0) return;

      try {
        const url = new URL(details.url);
        if (!isRelevantCidRequestPath(url.pathname)) return;

        const cid = numericString(url.searchParams.get('cid'));
        if (!cid) return;

        const aid = numericString(url.searchParams.get('aid'));
        const requestEpId = numericString(url.searchParams.get('ep_id'));
        const registeredEpId = tabEpisodeMap.get(details.tabId) ?? null;

        if (requestEpId && registeredEpId && requestEpId !== registeredEpId) {
          return;
        }

        const candidate: NetworkCidCandidatePayload = {
          epId: requestEpId ?? registeredEpId,
          cid,
          aid,
          source: 'network_observed',
          requestedAt: Date.now(),
          path: url.pathname,
        };

        rememberCandidate(details.tabId, candidate);

        if (registeredEpId && (candidate.epId === null || candidate.epId === registeredEpId)) {
          browser.tabs
            .sendMessage(details.tabId, {
              type: MSG_CID_CANDIDATE,
              candidate,
            })
            .catch(() => {
              // Content script may not be ready; cached candidate remains available.
            });
        }
      } catch {
        // Ignore malformed URLs.
      }
    },
    {
      urls: ['*://*.bilibili.com/*', '*://bilibili.com/*'],
    },
  );
});

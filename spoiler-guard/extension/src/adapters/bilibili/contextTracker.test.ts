import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  MSG_REGISTER_BANGUMI_CONTEXT,
  MSG_REQUEST_PAGE_STATE,
  MSG_REQUEST_RECENT_CID,
} from '../../shared/messages';
import { BilibiliBangumiContextTracker } from './contextTracker';

type Listener = () => void;

interface FakeVideo {
  currentTime: number;
  duration: number;
  paused: boolean;
  readyState: number;
  addEventListener(type: string, listener: Listener): void;
  removeEventListener(type: string, listener: Listener): void;
  emit(type: string): void;
}

function makeVideo(
  overrides: Partial<Pick<FakeVideo, 'currentTime' | 'duration' | 'paused' | 'readyState'>> = {},
): FakeVideo {
  const listeners = new Map<string, Set<Listener>>();
  return {
    currentTime: overrides.currentTime ?? 1881.75,
    duration: overrides.duration ?? 3533,
    paused: overrides.paused ?? false,
    readyState: overrides.readyState ?? 4,
    addEventListener(type, listener) {
      const set = listeners.get(type) ?? new Set<Listener>();
      set.add(listener);
      listeners.set(type, set);
    },
    removeEventListener(type, listener) {
      listeners.get(type)?.delete(listener);
    },
    emit(type) {
      for (const listener of listeners.get(type) ?? []) listener();
    },
  };
}

describe('BilibiliBangumiContextTracker', () => {
  let video: FakeVideo;
  let mutationCallbacks: Array<() => void>;
  let popstateListeners: Set<Listener>;
  let pageStateResponse: { found: boolean; cid?: string; aid?: string | null; reason?: string };
  let recentCandidates: unknown[];
  let fakeWindow: {
    location: { href: string };
    addEventListener(type: string, listener: Listener): void;
    removeEventListener(type: string, listener: Listener): void;
  };

  beforeEach(() => {
    video = makeVideo();
    mutationCallbacks = [];
    popstateListeners = new Set();
    pageStateResponse = { found: true, cid: '36003632', aid: '21818385' };
    recentCandidates = [];

    fakeWindow = {
      location: { href: 'https://www.bilibili.com/bangumi/play/ep204577' },
      addEventListener: (type, listener) => {
        if (type === 'popstate') popstateListeners.add(listener);
      },
      removeEventListener: (type, listener) => {
        if (type === 'popstate') popstateListeners.delete(listener);
      },
    };

    vi.stubGlobal('CustomEvent', class StubCustomEvent {
      constructor(
        public type: string,
        public options?: unknown,
      ) {}
    });
    vi.stubGlobal('document', {
      querySelector: () => video,
      dispatchEvent: () => true,
    });
    vi.stubGlobal('window', fakeWindow);
    vi.stubGlobal('history', {
      pushState: () => undefined,
      replaceState: () => undefined,
    });
    vi.stubGlobal('browser', {
      runtime: {
        onMessage: {
          addListener: () => undefined,
          removeListener: () => undefined,
        },
        sendMessage: (message: { type: string }) => {
          if (message.type === MSG_REGISTER_BANGUMI_CONTEXT) return Promise.resolve({ ok: true });
          if (message.type === MSG_REQUEST_RECENT_CID) {
            return Promise.resolve({ candidates: recentCandidates });
          }
          if (message.type === MSG_REQUEST_PAGE_STATE) return Promise.resolve(pageStateResponse);
          return Promise.resolve(undefined);
        },
      },
    });
    vi.stubGlobal('MutationObserver', class StubMutationObserver {
      constructor(callback: () => void) {
        mutationCallbacks.push(callback);
      }
      observe() {}
      disconnect() {}
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it('识别 ep_id、真实播放进度，并只接受经页面状态验证的 CID', async () => {
    const tracker = new BilibiliBangumiContextTracker();
    tracker.start();

    await vi.waitFor(() => expect(tracker.getSnapshot().contextStatus).toBe('ready'));

    const snapshot = tracker.getSnapshot();
    expect(snapshot.platform).toBe('bilibili');
    expect(snapshot.kind).toBe('bangumi');
    expect(snapshot.epId).toBe('204577');
    expect(snapshot.cid).toBe('36003632');
    expect(snapshot.aid).toBe('21818385');
    expect(snapshot.cidSource).toBe('page_state');
    expect(snapshot.currentTimeMs).toBe(1_881_750);
    expect(snapshot.durationMs).toBe(3_533_000);
    expect(snapshot.paused).toBe(false);
    expect(snapshot.readyState).toBe(4);
    expect(snapshot.progressReadable).toBe(true);

    tracker.stop();
  });

  it('暂停、播放和 seek 后状态正确更新', async () => {
    const tracker = new BilibiliBangumiContextTracker();
    tracker.start();
    await vi.waitFor(() => expect(tracker.getSnapshot().contextStatus).toBe('ready'));

    video.paused = true;
    video.emit('pause');
    expect(tracker.getSnapshot().paused).toBe(true);

    video.currentTime = 100;
    video.emit('seeked');
    expect(tracker.getSnapshot().currentTimeMs).toBe(100_000);

    video.paused = false;
    video.emit('play');
    expect(tracker.getSnapshot().paused).toBe(false);
    expect(tracker.getSnapshot().currentTimeMs).toBe(100_000);

    tracker.stop();
  });

  it('切换剧集后旧 ep_id、CID 与 generation 不会残留', async () => {
    const tracker = new BilibiliBangumiContextTracker();
    tracker.start();
    await vi.waitFor(() => expect(tracker.getSnapshot().contextStatus).toBe('ready'));

    const oldContextGeneration = tracker.getSnapshot().contextGeneration;
    const oldVideoGeneration = tracker.getSnapshot().videoGeneration;

    pageStateResponse = { found: false, reason: 'simulated_no_matching_episode' };
    recentCandidates = [];
    fakeWindow.location.href = 'https://www.bilibili.com/bangumi/play/ep999999';
    for (const listener of popstateListeners) listener();
    await vi.waitFor(() => expect(tracker.getSnapshot().epId).toBe('999999'));
    await Promise.resolve();
    await Promise.resolve();

    const snapshot = tracker.getSnapshot();
    expect(snapshot.epId).toBe('999999');
    expect(snapshot.cid).toBeNull();
    expect(snapshot.aid).toBeNull();
    expect(snapshot.cidSource).toBeNull();
    expect(snapshot.contextGeneration).toBeGreaterThan(oldContextGeneration);
    expect(snapshot.videoGeneration).toBeGreaterThan(oldVideoGeneration);
    expect(snapshot.contextStatus).toBe('pending');

    tracker.stop();
  });

  it('video 元素被替换后重新绑定，旧 video 事件不再覆盖新上下文', async () => {
    const tracker = new BilibiliBangumiContextTracker();
    tracker.start();
    await vi.waitFor(() => expect(tracker.getSnapshot().contextStatus).toBe('ready'));

    const oldVideo = video;
    const oldVideoGeneration = tracker.getSnapshot().videoGeneration;
    const oldContextGeneration = tracker.getSnapshot().contextGeneration;
    pageStateResponse = { found: false, reason: 'simulated_no_matching_episode' };
    recentCandidates = [];

    video = makeVideo({ currentTime: 10, duration: 100, paused: true, readyState: 4 });
    for (const callback of mutationCallbacks) callback();
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();

    const snapshot = tracker.getSnapshot();
    expect(snapshot.videoGeneration).toBe(oldVideoGeneration + 1);
    expect(snapshot.contextGeneration).toBeGreaterThan(oldContextGeneration);
    expect(snapshot.currentTimeMs).toBe(10_000);
    expect(snapshot.durationMs).toBe(100_000);
    expect(snapshot.paused).toBe(true);
    expect(snapshot.cid).toBeNull();

    const timeBeforeStaleEvent = snapshot.currentTimeMs;
    oldVideo.currentTime = 999;
    oldVideo.emit('seeked');
    expect(tracker.getSnapshot().currentTimeMs).toBe(timeBeforeStaleEvent);

    tracker.stop();
  });

  it('CID 无法可靠获取时明确返回 unavailable', async () => {
    vi.useFakeTimers();
    pageStateResponse = { found: false, reason: 'simulated_no_verified_cid' };
    recentCandidates = [];
    const tracker = new BilibiliBangumiContextTracker();
    tracker.start();

    await vi.advanceTimersByTimeAsync(4_000);

    const snapshot = tracker.getSnapshot();
    expect(snapshot.epId).toBe('204577');
    expect(snapshot.cid).toBeNull();
    expect(snapshot.contextStatus).toBe('unavailable');
    expect(snapshot.reason).toContain('unavailable');

    tracker.stop();
  });
});

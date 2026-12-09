import {
  applyCidCandidate,
  applyVideoState,
  createInitialContext,
  markCidUnavailable,
  markVideoDetached,
  normalizeId,
} from './contextState';
import type { BilibiliVideoContext, CidCandidate } from './contextTypes';
import {
  bindVideoEvents,
  findBilibiliVideo,
  observeVideoReplacement,
  readVideoState,
} from './videoProbe';
import { parseBangumiEpIdFromUrl } from './urlContext';
import {
  MSG_CID_CANDIDATE,
  MSG_REGISTER_BANGUMI_CONTEXT,
  MSG_REQUEST_PAGE_STATE,
  MSG_REQUEST_RECENT_CID,
  type CidCandidateMessage,
  type NetworkCidCandidatePayload,
  type PageStateResponse,
} from '../../shared/messages';

const CID_UNAVAILABLE_TIMEOUT_MS = 4_000;

type ContextListener = (context: BilibiliVideoContext) => void;

interface RecentCidResponse {
  candidates?: NetworkCidCandidatePayload[];
}

interface PageStateResponseWithGeneration extends PageStateResponse {
  generation?: number;
}

export class BilibiliBangumiContextTracker {
  private current: BilibiliVideoContext = createInitialContext(null, 0, 0, Date.now());
  private listeners = new Set<ContextListener>();
  private video: HTMLVideoElement | null = null;
  private detachVideoEvents: (() => void) | null = null;
  private stopVideoObserver: (() => void) | null = null;
  private started = false;

  private generation = 0;
  private videoGeneration = 0;
  private contextStartedAt = Date.now();
  private cidTimer: ReturnType<typeof setTimeout> | null = null;
  private cidSourcesRequestedGeneration = -1;
  private readyRetryGeneration = -1;

  private originalPushState: typeof history.pushState | null = null;
  private originalReplaceState: typeof history.replaceState | null = null;

  start(): void {
    if (this.started) return;
    this.started = true;

    this.patchHistory();
    window.addEventListener('popstate', this.onLocationChange);
    browser.runtime.onMessage.addListener(this.onRuntimeMessage);

    this.applyUrlContext(true);
    this.attachVideo(findBilibiliVideo());

    this.stopVideoObserver = observeVideoReplacement((video) => {
      this.attachVideo(video);
    });
  }

  stop(): void {
    if (!this.started) return;
    this.started = false;

    window.removeEventListener('popstate', this.onLocationChange);
    browser.runtime.onMessage.removeListener(this.onRuntimeMessage);
    this.detachVideoEvents?.();
    this.detachVideoEvents = null;
    this.stopVideoObserver?.();
    this.stopVideoObserver = null;
    this.clearCidTimer();

    if (this.originalPushState) history.pushState = this.originalPushState;
    if (this.originalReplaceState) history.replaceState = this.originalReplaceState;
    this.originalPushState = null;
    this.originalReplaceState = null;
  }

  subscribe(listener: ContextListener): () => void {
    this.listeners.add(listener);
    listener(this.getSnapshot());
    return () => this.listeners.delete(listener);
  }

  getSnapshot(): BilibiliVideoContext {
    return { ...this.current };
  }

  private emit(): void {
    const snapshot = this.getSnapshot();
    console.debug('[spoiler-guard][T1-A] context', snapshot);
    document.dispatchEvent(
      new CustomEvent('spoiler-guard:context', {
        detail: snapshot,
      }),
    );
    for (const listener of this.listeners) {
      listener(snapshot);
    }
  }

  private patchHistory(): void {
    this.originalPushState = history.pushState;
    this.originalReplaceState = history.replaceState;

    history.pushState = (...args) => {
      const result = this.originalPushState?.apply(history, args);
      queueMicrotask(() => this.onLocationChange());
      return result;
    };

    history.replaceState = (...args) => {
      const result = this.originalReplaceState?.apply(history, args);
      queueMicrotask(() => this.onLocationChange());
      return result;
    };
  }

  private onLocationChange = (): void => {
    this.applyUrlContext(false);
    this.attachVideo(findBilibiliVideo());
  };

  private applyUrlContext(initial: boolean): void {
    const epId = parseBangumiEpIdFromUrl(window.location.href);
    if (epId === this.current.epId && !initial) return;

    this.generation += 1;
    this.contextStartedAt = initial && performance.timeOrigin > 0 ? Math.floor(performance.timeOrigin) : Date.now();
    this.clearCidTimer();
    this.cidSourcesRequestedGeneration = -1;
    this.readyRetryGeneration = -1;

    this.current = createInitialContext(epId, this.generation, this.videoGeneration, Date.now());
    this.registerEpisode(epId);

    if (epId) {
      void this.requestCidSources(this.generation);
      this.scheduleCidTimeout(this.generation);
    }

    this.emit();
  }

  private registerEpisode(epId: string | null): void {
    void browser.runtime
      .sendMessage({
        type: MSG_REGISTER_BANGUMI_CONTEXT,
        epId,
      })
      .catch(() => {
        // Background may not be ready yet; cached requests are still retried later.
      });
  }

  private attachVideo(video: HTMLVideoElement | null): void {
    if (video === this.video && this.current.videoAttached) return;

    this.detachVideoEvents?.();
    this.detachVideoEvents = null;
    this.video = video;
    this.videoGeneration += 1;
    this.generation += 1;
    this.clearCidTimer();
    this.cidSourcesRequestedGeneration = -1;
    this.readyRetryGeneration = -1;

    const base: BilibiliVideoContext = {
      ...this.current,
      cid: null,
      aid: null,
      cidSource: null,
      aidSource: null,
      contextStatus: this.current.epId ? 'pending' : 'unsupported_page',
      reason: this.current.epId
        ? 'video 元素已绑定或替换，等待重新验证 CID'
        : '当前页面不是 bangumi ep 播放页',
      contextGeneration: this.generation,
      videoGeneration: this.videoGeneration,
    };

    if (!video) {
      this.current = markVideoDetached(base, this.videoGeneration, Date.now());
      this.emit();
      return;
    }

    this.current = base;
    this.detachVideoEvents = bindVideoEvents(video, () => this.onVideoTick());
    this.current = applyVideoState(this.current, readVideoState(video), Date.now());
    this.emit();

    if (this.current.epId) {
      void this.requestCidSources(this.generation);
      this.scheduleCidTimeout(this.generation);
    }
  }

  private onVideoTick(): void {
    if (!this.video) return;

    this.current = applyVideoState(this.current, readVideoState(this.video), Date.now());
    this.emit();

    if (
      this.current.progressReadable &&
      !this.current.cid &&
      this.readyRetryGeneration !== this.generation
    ) {
      this.readyRetryGeneration = this.generation;
      void this.requestCidSources(this.generation);
    }
  }

  private onRuntimeMessage = (message: unknown): void => {
    if (
      typeof message === 'object' &&
      message !== null &&
      (message as { type?: unknown }).type === MSG_CID_CANDIDATE
    ) {
      const typed = message as CidCandidateMessage;
      this.handleNetworkCandidate(typed.candidate);
    }
  };

  private async requestCidSources(capturedGeneration: number): Promise<void> {
    if (!this.current.epId || capturedGeneration !== this.generation) return;
    if (this.cidSourcesRequestedGeneration === capturedGeneration && !this.current.progressReadable) {
      return;
    }
    this.cidSourcesRequestedGeneration = capturedGeneration;

    await this.requestRecentNetworkCandidates(capturedGeneration);
    await this.requestPageStateCandidates(capturedGeneration);
  }

  private async requestRecentNetworkCandidates(capturedGeneration: number): Promise<void> {
    try {
      const response = (await browser.runtime.sendMessage({
        type: MSG_REQUEST_RECENT_CID,
        epId: this.current.epId,
      })) as RecentCidResponse | undefined;

      if (capturedGeneration !== this.generation) return;
      const candidates = response?.candidates ?? [];
      for (const candidate of [...candidates].reverse()) {
        if (this.current.cid) break;
        this.handleNetworkCandidate(candidate, capturedGeneration);
      }
    } catch {
      // Network cache is an enhancement; page state may still provide CID.
    }
  }

  private async requestPageStateCandidates(capturedGeneration: number): Promise<void> {
    try {
      const response = (await browser.runtime.sendMessage({
        type: MSG_REQUEST_PAGE_STATE,
        epId: this.current.epId,
        generation: capturedGeneration,
      })) as PageStateResponseWithGeneration | undefined;

      if (capturedGeneration !== this.generation) return;
      if (!response?.found) return;

      const cid = normalizeId(response.cid);
      if (!cid) return;

      const aid = response.aid ? normalizeId(response.aid) : null;
      const candidate: CidCandidate = {
        epId: this.current.epId,
        cid,
        aid,
        source: 'page_state',
        requestedAt: Date.now(),
      };

      this.applyCandidate(candidate, capturedGeneration);
    } catch {
      // Page state probe failure is handled by unavailable timeout.
    }
  }

  private handleNetworkCandidate(
    payload: NetworkCidCandidatePayload,
    capturedGeneration?: number,
  ): void {
    if (capturedGeneration !== undefined && capturedGeneration !== this.generation) return;
    if (!this.current.epId) return;
    if (payload.epId !== null && payload.epId !== this.current.epId) return;
    if (payload.requestedAt < this.contextStartedAt) return;

    const cid = normalizeId(payload.cid);
    if (!cid) return;
    const aid = payload.aid ? normalizeId(payload.aid) : null;

    this.applyCandidate(
      {
        epId: payload.epId,
        cid,
        aid,
        source: 'network_observed',
        requestedAt: payload.requestedAt,
        path: payload.path,
      },
      capturedGeneration,
    );
  }

  private applyCandidate(candidate: CidCandidate, capturedGeneration?: number): void {
    if (capturedGeneration !== undefined && capturedGeneration !== this.generation) return;

    const result = applyCidCandidate(this.current, candidate, Date.now());
    if (!result.accepted) return;

    this.current = result.context;
    this.clearCidTimer();
    this.emit();
  }

  private scheduleCidTimeout(capturedGeneration: number): void {
    this.clearCidTimer();
    this.cidTimer = setTimeout(() => {
      if (capturedGeneration !== this.generation) return;
      if (!this.current.cid) {
        this.current = markCidUnavailable(
          this.current,
          '未获得可验证的 CID；CID 候选未硬编码，当前状态为 unavailable',
          Date.now(),
        );
        this.emit();
      }
    }, CID_UNAVAILABLE_TIMEOUT_MS);
  }

  private clearCidTimer(): void {
    if (this.cidTimer !== null) {
      clearTimeout(this.cidTimer);
      this.cidTimer = null;
    }
  }
}

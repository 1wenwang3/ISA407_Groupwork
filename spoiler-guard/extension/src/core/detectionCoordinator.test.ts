import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { DetectionCoordinator } from './detectionCoordinator';
import type { CommentCollectedEvent } from '../adapters/bilibili/commentTypes';
import type { DanmakuCollectedEvent } from '../adapters/bilibili/danmakuTypes';
import type { BilibiliVideoContext } from '../adapters/bilibili/contextTypes';
import type { DetectionResult } from '../shared/api';

type Listener<T> = (event: T) => void;
type SendMessage = (message: unknown) => Promise<unknown>;

class FakeCommentCollector {
  listeners: Listener<CommentCollectedEvent>[] = [];
  subscribeCalls = 0;

  subscribe(listener: Listener<CommentCollectedEvent>) {
    this.subscribeCalls += 1;
    this.listeners.push(listener);
    return () => {
      this.listeners = this.listeners.filter((item) => item !== listener);
    };
  }

  emit(event: CommentCollectedEvent) {
    for (const listener of [...this.listeners]) listener(event);
  }
}

class FakeDanmakuCollector {
  listeners: Listener<DanmakuCollectedEvent>[] = [];
  subscribeCalls = 0;

  subscribe(listener: Listener<DanmakuCollectedEvent>) {
    this.subscribeCalls += 1;
    this.listeners.push(listener);
    return () => {
      this.listeners = this.listeners.filter((item) => item !== listener);
    };
  }

  emit(event: DanmakuCollectedEvent) {
    for (const listener of [...this.listeners]) listener(event);
  }
}

interface SentPayload {
  items: Array<{
    client_id: string;
    cid: string | null;
    ep_id: string | null;
    source_type: 'comment' | 'reply' | 'danmaku';
  }>;
  generation: number;
  epId: string | null;
  cid: string | null;
}

function sentPayload(message: unknown): SentPayload {
  return (message as { payload: SentPayload }).payload;
}

function makeSuccess(results: DetectionResult[] = []) {
  return {
    ok: true as const,
    response: {
      results,
      processed_count: results.length,
      pending_count: 0,
      unsupported_count: 0,
      error_count: 0,
    },
  };
}

function makeSpoilerResult(clientContentId: string, spoilerTimeMs = 100_000): DetectionResult {
  return {
    client_content_id: clientContentId,
    is_spoiler: true,
    spoiler_time_ms: spoilerTimeMs,
    confidence: 0.99,
    status: 'ok',
    error: null,
    reason: null,
  };
}

function makeContext(overrides: Partial<BilibiliVideoContext> = {}): BilibiliVideoContext {
  return {
    platform: 'bilibili',
    kind: 'bangumi',
    epId: '204577',
    aid: null,
    cid: '36003632',
    currentTimeMs: 10_000,
    durationMs: 3_533_000,
    paused: false,
    readyState: 4,
    progressReadable: true,
    videoAttached: true,
    contextStatus: 'ready',
    cidSource: 'network_observed',
    aidSource: null,
    reason: 'ok',
    contextGeneration: 1,
    videoGeneration: 1,
    updatedAt: Date.now(),
    ...overrides,
  };
}

function makeElement(): Element {
  const attrs = new Map<string, string>();
  return {
    setAttribute: (k: string, v: string) => {
      attrs.set(k, v);
    },
    getAttribute: (k: string) => attrs.get(k) ?? null,
  } as unknown as Element;
}

function makeCommentEvent(
  text = 'spoiler text',
  element = makeElement(),
  type: 'main' | 'reply' = 'main',
): CommentCollectedEvent {
  return {
    kind: 'added',
    comment: {
      type,
      text,
      author: 'u',
      commentId: null,
      parentCommentId: null,
      contentStatus: 'text',
      collectedAt: Date.now(),
      element,
    },
  };
}

function makeDanmakuEvent(text = 'danmaku text', element = makeElement()): DanmakuCollectedEvent {
  return {
    kind: 'added',
    nodeReused: false,
    danmaku: {
      type: 'roll',
      text,
      danmakuId: null,
      collectedAt: Date.now(),
      element,
    },
  };
}

function makeCoordinator(comments: FakeCommentCollector, danmaku: FakeDanmakuCollector) {
  return new DetectionCoordinator(
    comments as unknown as ConstructorParameters<typeof DetectionCoordinator>[0],
    danmaku as unknown as ConstructorParameters<typeof DetectionCoordinator>[1],
  );
}

describe('DetectionCoordinator', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it('captures an initial comment emitted after start', async () => {
    const comments = new FakeCommentCollector();
    const danmaku = new FakeDanmakuCollector();
    const sendMessage = vi.fn<SendMessage>(async () => makeSuccess());
    vi.stubGlobal('browser', { runtime: { sendMessage } });

    const coordinator = makeCoordinator(comments, danmaku);
    coordinator.start();
    coordinator.updateContext(makeContext());

    comments.emit(makeCommentEvent('initial comment'));
    await vi.advanceTimersByTimeAsync(1300);

    expect(sendMessage).toHaveBeenCalledTimes(1);
    const payload = sentPayload(sendMessage.mock.calls[0]?.[0]);
    expect(payload.items).toHaveLength(1);
    expect(payload.items[0]?.source_type).toBe('comment');
    expect(coordinator.getStats().receivedComments).toBe(1);
    coordinator.stop();
  });

  it('captures an initial danmaku emitted after start', async () => {
    const comments = new FakeCommentCollector();
    const danmaku = new FakeDanmakuCollector();
    const sendMessage = vi.fn<SendMessage>(async () => makeSuccess());
    vi.stubGlobal('browser', { runtime: { sendMessage } });

    const coordinator = makeCoordinator(comments, danmaku);
    coordinator.start();
    coordinator.updateContext(makeContext());

    danmaku.emit(makeDanmakuEvent('initial danmaku'));
    await vi.advanceTimersByTimeAsync(1300);

    expect(sendMessage).toHaveBeenCalledTimes(1);
    const payload = sentPayload(sendMessage.mock.calls[0]?.[0]);
    expect(payload.items).toHaveLength(1);
    expect(payload.items[0]?.source_type).toBe('danmaku');
    expect(coordinator.getStats().receivedDanmaku).toBe(1);
    coordinator.stop();
  });

  it('does not add duplicate subscriptions on repeated start', async () => {
    const comments = new FakeCommentCollector();
    const danmaku = new FakeDanmakuCollector();
    const sendMessage = vi.fn<SendMessage>(async () => makeSuccess());
    vi.stubGlobal('browser', { runtime: { sendMessage } });

    const coordinator = makeCoordinator(comments, danmaku);
    coordinator.start();
    coordinator.start();
    coordinator.updateContext(makeContext());

    comments.emit(makeCommentEvent('single event'));
    await vi.advanceTimersByTimeAsync(1300);

    expect(comments.subscribeCalls).toBe(1);
    expect(danmaku.subscribeCalls).toBe(1);
    expect(sendMessage).toHaveBeenCalledTimes(1);
    expect(sentPayload(sendMessage.mock.calls[0]?.[0]).items).toHaveLength(1);
    coordinator.stop();
  });

  it('keeps pending data when cid resolves from null to a value', async () => {
    const comments = new FakeCommentCollector();
    const danmaku = new FakeDanmakuCollector();
    const sendMessage = vi.fn<SendMessage>(async () => makeSuccess());
    vi.stubGlobal('browser', { runtime: { sendMessage } });

    const coordinator = makeCoordinator(comments, danmaku);
    coordinator.start();
    coordinator.updateContext(makeContext({ cid: null }));

    comments.emit(makeCommentEvent('pending comment'));
    coordinator.updateContext(makeContext({ cid: '36003632' }));
    await vi.advanceTimersByTimeAsync(1300);

    expect(sendMessage).toHaveBeenCalledTimes(1);
    const payload = sentPayload(sendMessage.mock.calls[0]?.[0]);
    expect(payload.cid).toBe('36003632');
    expect(payload.items).toHaveLength(1);
    expect(payload.items[0]?.cid).toBe('36003632');
    coordinator.stop();
  });

  it('never sends old episode data to a newly selected episode', async () => {
    const comments = new FakeCommentCollector();
    const danmaku = new FakeDanmakuCollector();
    const sendMessage = vi.fn<SendMessage>(async () => makeSuccess());
    vi.stubGlobal('browser', { runtime: { sendMessage } });

    const coordinator = makeCoordinator(comments, danmaku);
    coordinator.start();
    coordinator.updateContext(makeContext({ epId: '204577', cid: '36003632' }));
    comments.emit(makeCommentEvent('old episode comment'));

    coordinator.updateContext(makeContext({ epId: '204578', cid: '36003633', currentTimeMs: 0 }));
    comments.emit(makeCommentEvent('new episode comment'));
    await vi.advanceTimersByTimeAsync(1300);

    expect(sendMessage).toHaveBeenCalledTimes(1);
    const payload = sentPayload(sendMessage.mock.calls[0]?.[0]);
    expect(payload.epId).toBe('204578');
    expect(payload.items).toHaveLength(1);
    expect(payload.items[0]?.ep_id).toBe('204578');
    coordinator.stop();
  });

  it('ignores a stale response after an episode switch', async () => {
    const comments = new FakeCommentCollector();
    const danmaku = new FakeDanmakuCollector();
    const element = makeElement();

    let resolveFirst: ((value: unknown) => void) | undefined;
    const sendMessage = vi.fn<SendMessage>(
      () =>
        new Promise((resolve) => {
          resolveFirst = resolve;
        }),
    );
    vi.stubGlobal('browser', { runtime: { sendMessage } });

    const coordinator = makeCoordinator(comments, danmaku);
    coordinator.start();
    coordinator.updateContext(makeContext({ epId: '204577', cid: '36003632' }));

    comments.emit(makeCommentEvent('spoiler text', element));
    await vi.advanceTimersByTimeAsync(1300);
    expect(sendMessage).toHaveBeenCalledTimes(1);

    const firstId = sentPayload(sendMessage.mock.calls[0]?.[0]).items[0]?.client_id as string;
    coordinator.updateContext(makeContext({ epId: '204578', cid: '36003633', currentTimeMs: 0 }));

    resolveFirst?.(makeSuccess([makeSpoilerResult(firstId)]));
    await vi.runAllTimersAsync();

    expect(element.getAttribute('data-spoiler-guard-mask')).not.toBe('true');
    coordinator.stop();
  });

  it('ignores an old-cid response and resends the batch with the resolved cid', async () => {
    const comments = new FakeCommentCollector();
    const danmaku = new FakeDanmakuCollector();
    const element = makeElement();

    let resolveFirst: ((value: unknown) => void) | undefined;
    const sendMessage = vi
      .fn<SendMessage>()
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveFirst = resolve;
          }),
      )
      .mockResolvedValueOnce(makeSuccess());
    vi.stubGlobal('browser', { runtime: { sendMessage } });

    const coordinator = makeCoordinator(comments, danmaku);
    coordinator.start();
    coordinator.updateContext(makeContext({ cid: null }));

    comments.emit(makeCommentEvent('cid stale spoiler', element));
    await vi.advanceTimersByTimeAsync(1300);
    expect(sendMessage).toHaveBeenCalledTimes(1);

    const firstId = sentPayload(sendMessage.mock.calls[0]?.[0]).items[0]?.client_id as string;
    expect(sentPayload(sendMessage.mock.calls[0]?.[0]).items[0]?.cid).toBeNull();

    coordinator.updateContext(makeContext({ cid: '36003632' }));
    resolveFirst?.(makeSuccess([makeSpoilerResult(firstId)]));
    await vi.advanceTimersByTimeAsync(1300);

    expect(sendMessage).toHaveBeenCalledTimes(2);
    const secondPayload = sentPayload(sendMessage.mock.calls[1]?.[0]);
    expect(secondPayload.cid).toBe('36003632');
    expect(secondPayload.items[0]?.client_id).toBe(firstId);
    expect(secondPayload.items[0]?.cid).toBe('36003632');
    // The old-cid result must not mark the still-current item.
    expect(element.getAttribute('data-spoiler-guard-mask')).not.toBe('true');
    coordinator.stop();
  });

  it('uses latest playback time when evaluating returned results', async () => {
    const comments = new FakeCommentCollector();
    const danmaku = new FakeDanmakuCollector();
    const element = makeElement();

    const sendMessage = vi.fn(async (msg: unknown) => {
      const payload = sentPayload(msg);
      return makeSuccess([makeSpoilerResult(payload.items[0]?.client_id as string, 60_000)]);
    });
    vi.stubGlobal('browser', { runtime: { sendMessage } });

    const coordinator = makeCoordinator(comments, danmaku);
    coordinator.start();
    coordinator.updateContext(makeContext({ currentTimeMs: 10_000 }));

    comments.emit(makeCommentEvent('spoiler text', element));
    await vi.advanceTimersByTimeAsync(1300);
    expect(element.getAttribute('data-spoiler-guard-mask')).toBe('true');

    // Playback catches up - same result should no longer mask.
    coordinator.updateContext(makeContext({ currentTimeMs: 61_000 }));
    expect(element.getAttribute('data-spoiler-guard-mask')).toBe('false');

    coordinator.stop();
  });

  it('keeps diagnostics free of comment text, danmaku text, and token values', async () => {
    const comments = new FakeCommentCollector();
    const danmaku = new FakeDanmakuCollector();
    const sendMessage = vi.fn<SendMessage>(async () => makeSuccess());
    vi.stubGlobal('browser', { runtime: { sendMessage } });

    const logged: unknown[][] = [];
    // 统计日志已从 debug 提为 info（debug 在 Chrome 默认被 Verbose 过滤隐藏）。
    for (const level of ['debug', 'info'] as const) {
      vi.spyOn(console, level).mockImplementation((...args: unknown[]) => {
        logged.push(args);
      });
    }

    const coordinator = makeCoordinator(comments, danmaku);
    coordinator.start();
    coordinator.updateContext(makeContext());

    comments.emit(makeCommentEvent('SECRET_COMMENT_BODY_123'));
    danmaku.emit(makeDanmakuEvent('SECRET_DANMAKU_BODY_456'));
    await vi.advanceTimersByTimeAsync(1300);

    const serialized = JSON.stringify(logged);
    expect(serialized).not.toContain('SECRET_COMMENT_BODY_123');
    expect(serialized).not.toContain('SECRET_DANMAKU_BODY_456');
    expect(serialized).not.toContain('X-Local-Token');
    expect(serialized).not.toContain('localToken');
    expect(serialized).not.toContain('secret-token-value');
    expect(serialized).toContain('receivedComments');
    coordinator.stop();
  });
});

import type { BilibiliVideoContext } from '../adapters/bilibili/contextTypes';
import { resolveEpisodeNo } from '../adapters/bilibili/episodeNumber';
import { BilibiliCommentCollector } from '../adapters/bilibili/commentObserver';
import { BilibiliDanmakuCollector } from '../adapters/bilibili/danmakuObserver';
import type { CommentCollectedEvent } from '../adapters/bilibili/commentTypes';
import type { DanmakuCollectedEvent } from '../adapters/bilibili/danmakuTypes';
import type { DetectionResult } from '../shared/api';
import { MSG_DETECTION_BATCH, type DetectionBatchResponse } from '../shared/detectionProtocol';
import { DetectionBuffer } from './detectionBuffer';
import { decideMask, MIN_STAGE_MATCH_TO_MASK } from './detectionDecision';
import { getEpisodeMap } from '../shared/settings';

interface TrackedItem {
  clientId: string;
  element: Element;
  latestResult: DetectionResult | null;
}

export interface DetectionCoordinatorStats {
  receivedComments: number;
  receivedReplies: number;
  receivedDanmaku: number;
  enqueued: number;
  dropped: Record<string, number>;
  pendingResults: number;
  maskedTrue: number;
}

function hashString(input: string): string {
  let hash = 2166136261;
  for (let i = 0; i < input.length; i += 1) {
    hash ^= input.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0).toString(36);
}

function createClientId(prefix: string, seed: string): string {
  return `${prefix}:${hashString(seed)}`;
}

function createDropCounters(): Record<string, number> {
  return {
    no_context: 0,
    no_ep: 0,
    empty_text: 0,
    unsupported_content: 0,
  };
}

export class DetectionCoordinator {
  private context: BilibiliVideoContext | null = null;
  private generation = 0;
  private readonly tracked = new Map<string, TrackedItem>();
  private readonly buffer: DetectionBuffer;
  private readonly stats: DetectionCoordinatorStats = {
    receivedComments: 0,
    receivedReplies: 0,
    receivedDanmaku: 0,
    enqueued: 0,
    dropped: createDropCounters(),
    pendingResults: 0,
    maskedTrue: 0,
  };
  private lastLogAt = 0;
  private statsDirty = false;
  private started = false;
  private unsubscribers: Array<() => void> = [];

  constructor(
    private readonly commentCollector: BilibiliCommentCollector,
    private readonly danmakuCollector: BilibiliDanmakuCollector,
  ) {
    this.buffer = new DetectionBuffer(async (items) => {
      const generation = this.generation;
      const epId = this.context?.epId ?? null;
      const cid = this.context?.cid ?? null;
      // ep_id 与集号无推导关系，取配置映射；取不到就是 null，后端按 pending 处理。
      // 存储读取失败绝不能拖垮整批检测，所以这里吞掉异常退化为「未知集号」。
      let episodeNo: number | null = null;
      try {
        episodeNo = resolveEpisodeNo(epId, await getEpisodeMap());
      } catch {
        episodeNo = null;
      }

      try {
        const response = (await browser.runtime.sendMessage({
          type: MSG_DETECTION_BATCH,
          payload: {
            items,
            generation,
            epId,
            cid,
            episode_no: episodeNo,
          },
        })) as DetectionBatchResponse | undefined;

        if (!response || !response.ok) {
          this.markDirty('send_failed');
          return {
            ok: false,
            retryable: response?.retryable ?? true,
          };
        }

        if (generation !== this.generation || cid !== (this.context?.cid ?? null)) {
          // Episode or CID changed while the request was in flight. Do not
          // apply this response to the new context; the buffer will resend the
          // batch with the current context when only CID changed.
          this.markDirty('stale_response');
          return { ok: true, retryable: false };
        }

        this.applyResults(response.response.results, generation);
        return { ok: true, retryable: false };
      } catch {
        this.markDirty('send_exception');
        return { ok: false, retryable: true };
      }
    });
  }

  start(): void {
    if (this.started) return;
    this.started = true;
    this.unsubscribers = [
      this.commentCollector.subscribe(this.onComment),
      this.danmakuCollector.subscribe(this.onDanmaku),
    ];
  }

  stop(): void {
    for (const unsubscribe of this.unsubscribers) unsubscribe();
    this.unsubscribers = [];
    this.started = false;
    this.buffer.dispose();
    this.tracked.clear();
  }

  /** Called after token/backend settings change so failed items can resend. */
  retryFailed(): void {
    this.buffer.retryFailed();
    this.markDirty('retry_failed');
  }

  getStats(): DetectionCoordinatorStats & { buffer: ReturnType<DetectionBuffer['getStats']> } {
    return {
      ...this.stats,
      dropped: { ...this.stats.dropped },
      buffer: this.buffer.getStats(),
    };
  }

  updateContext(context: BilibiliVideoContext): void {
    const prev = this.context;
    const epChanged = prev?.epId !== context.epId;
    this.context = context;

    if (epChanged) {
      this.generation += 1;
      this.tracked.clear();
      this.buffer.setContext(context.epId, context.cid);
      this.markDirty('ep_changed');
    } else if (prev?.cid !== context.cid) {
      // Same episode: CID may resolve late. Keep queued/tracked items.
      this.buffer.setContext(context.epId, context.cid);
      this.markDirty('cid_updated');
    }

    this.evaluateAll();
  }

  private onComment = (event: CommentCollectedEvent): void => {
    const isReply = event.comment.type === 'reply';
    if (isReply) this.stats.receivedReplies += 1;
    else this.stats.receivedComments += 1;

    if (!this.context?.epId) {
      this.stats.dropped.no_ep += 1;
      this.markDirty('drop_no_ep');
      return;
    }

    const comment = event.comment;
    const text = comment.text.trim();
    if (!text) {
      this.stats.dropped.empty_text += 1;
      this.markDirty('drop_empty');
      return;
    }
    if (comment.contentStatus !== 'text') {
      this.stats.dropped.unsupported_content += 1;
      this.markDirty('drop_unsupported');
      return;
    }

    const clientIdSource = comment.commentId ? 'bilibili_comment_id' : 'client_generated';
    const seed = comment.commentId
      ? `comment:${comment.type}:${comment.commentId}`
      : `comment:${comment.type}:${comment.author ?? ''}:${text}`;
    const clientId = createClientId('comment', seed);

    this.tracked.set(clientId, {
      clientId,
      element: comment.element,
      latestResult: this.tracked.get(clientId)?.latestResult ?? null,
    });

    const sourceType = isReply ? 'reply' : 'comment';
    if (
      this.buffer.enqueue({
        client_id: clientId,
        client_id_source: clientIdSource,
        source_type: sourceType,
        text,
        ep_id: this.context.epId,
        cid: this.context.cid,
        collected_at_ms: comment.collectedAt,
        video_time_ms: this.context.currentTimeMs,
      })
    ) {
      this.stats.enqueued += 1;
      this.markDirty('comment_enqueued');
    }
  };

  private onDanmaku = (event: DanmakuCollectedEvent): void => {
    this.stats.receivedDanmaku += 1;

    if (!this.context?.epId) {
      this.stats.dropped.no_ep += 1;
      this.markDirty('drop_no_ep');
      return;
    }

    const danmaku = event.danmaku;
    const text = danmaku.text.trim();
    if (!text) {
      this.stats.dropped.empty_text += 1;
      this.markDirty('drop_empty');
      return;
    }

    // No stable danmaku ID is verified; keep deterministic-ish key by content
    // and collection time to avoid dropping reused-node text updates.
    const clientId = createClientId(
      'danmaku',
      `danmaku:${danmaku.type}:${text}:${danmaku.collectedAt}`,
    );

    this.tracked.set(clientId, {
      clientId,
      element: danmaku.element,
      latestResult: null,
    });

    if (
      this.buffer.enqueue({
        client_id: clientId,
        client_id_source: 'client_generated',
        source_type: 'danmaku',
        text,
        ep_id: this.context.epId,
        cid: this.context.cid,
        collected_at_ms: danmaku.collectedAt,
        video_time_ms: this.context.currentTimeMs,
      })
    ) {
      this.stats.enqueued += 1;
      this.markDirty('danmaku_enqueued');
    }
  };

  private applyResults(results: DetectionResult[], generation: number): void {
    if (generation !== this.generation) return;
    let pending = 0;
    for (const result of results) {
      if (result.status === 'pending') pending += 1;
      const tracked = this.tracked.get(result.client_content_id);
      if (!tracked) continue;
      tracked.latestResult = result;
    }
    this.stats.pendingResults += pending;
    this.markDirty('results_applied');
    this.evaluateAll();
  }

  private evaluateAll(): void {
    const currentTimeMs = this.context?.currentTimeMs ?? 0;
    let maskedTrue = 0;
    for (const item of this.tracked.values()) {
      if (!item.latestResult) continue;
      const decision = decideMask(item.latestResult, currentTimeMs, {
        minConfidence: MIN_STAGE_MATCH_TO_MASK,
      });
      if (decision.shouldMask) maskedTrue += 1;
      try {
        item.element.setAttribute('data-spoiler-guard-mask', decision.shouldMask ? 'true' : 'false');
        item.element.setAttribute('data-spoiler-guard-reason', decision.reason);
      } catch {
        // Element may be detached; ignore.
      }
    }
    this.stats.maskedTrue = maskedTrue;
  }

  private markDirty(_reason: string): void {
    void _reason;
    this.statsDirty = true;
    this.maybeLog();
  }

  private maybeLog(): void {
    if (!this.statsDirty) return;
    const now = Date.now();
    if (now - this.lastLogAt < 5000) return;
    this.lastLogAt = now;
    this.statsDirty = false;
    // No token, no comment/danmaku text.
    console.info('[spoiler-guard][detection-coordinator]', this.getStats());
  }
}

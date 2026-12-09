import type { DetectionRequestItem } from '../shared/api';

export interface DetectionBufferOptions {
  maxBatchSize: number;
  flushDelayMs: number;
  maxRetries: number;
  baseRetryDelayMs: number;
  maxTextLength: number;
  /** Minimum interval between summary debug logs. 0 disables logs. */
  logIntervalMs: number;
}

export interface DetectionBatchSenderResult {
  ok: boolean;
  retryable: boolean;
}

export type DetectionBatchSender = (items: DetectionRequestItem[]) => Promise<DetectionBatchSenderResult>;

export interface DetectionBufferStats {
  enqueued: number;
  dropped: {
    disposed: number;
    context_mismatch: number;
    blank_text: number;
    too_long: number;
    duplicate_sent: number;
    duplicate_queued: number;
  };
  flushes: number;
  batchesSent: number;
  batchesSucceeded: number;
  batchesFailed: number;
  batchesFailedRetryable: number;
  batchesFailedNonRetryable: number;
  itemsSentSuccessfully: number;
  retriesScheduled: number;
}

const DEFAULT_OPTIONS: DetectionBufferOptions = {
  maxBatchSize: 10,
  flushDelayMs: 1200,
  maxRetries: 2,
  baseRetryDelayMs: 1000,
  maxTextLength: 500,
  logIntervalMs: 5000,
};

function createStats(): DetectionBufferStats {
  return {
    enqueued: 0,
    dropped: {
      disposed: 0,
      context_mismatch: 0,
      blank_text: 0,
      too_long: 0,
      duplicate_sent: 0,
      duplicate_queued: 0,
    },
    flushes: 0,
    batchesSent: 0,
    batchesSucceeded: 0,
    batchesFailed: 0,
    batchesFailedRetryable: 0,
    batchesFailedNonRetryable: 0,
    itemsSentSuccessfully: 0,
    retriesScheduled: 0,
  };
}

export class DetectionBuffer {
  private readonly options: DetectionBufferOptions;
  private readonly sendBatch: DetectionBatchSender;
  private readonly queued: DetectionRequestItem[] = [];
  /** Only items that were successfully handled by the backend. */
  private readonly sentIds = new Set<string>();
  /** Items currently in-flight; prevents duplicate enqueue while request is active. */
  private readonly inFlightIds = new Set<string>();
  private flushTimer: ReturnType<typeof setTimeout> | null = null;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private retryCount = 0;
  private manualRetryRequested = false;
  private inFlight = false;
  private disposed = false;
  private generation = 0;
  private epId: string | null = null;
  private cid: string | null = null;
  private readonly stats: DetectionBufferStats = createStats();
  private lastLogAt = 0;
  private statsDirty = false;

  constructor(sendBatch: DetectionBatchSender, options?: Partial<DetectionBufferOptions>) {
    this.sendBatch = sendBatch;
    this.options = { ...DEFAULT_OPTIONS, ...options };
  }

  /**
   * Update the active detection context.
   *
   * - epId change: hard reset (old episode data must never leak to new episode).
   * - same epId, cid changed: keep queue/sent state, update context fields so
   *   pending and future requests use the latest cid. An in-flight response
   *   from the old cid is ignored and its batch is requeued with the new cid.
   */
  setContext(epId: string | null, cid: string | null): void {
    if (epId === this.epId && cid === this.cid) return;

    const epChanged = epId !== this.epId;
    this.generation += 1;
    this.epId = epId;
    this.cid = cid;

    if (epChanged) {
      this.queued.length = 0;
      this.sentIds.clear();
      this.inFlightIds.clear();
      this.retryCount = 0;
      this.manualRetryRequested = false;
      this.clearFlushTimer();
      this.clearRetryTimer();
      this.markDirty('context_reset_ep');
      return;
    }

    // Same episode, CID resolved/changed: keep pending items, patch their cid.
    for (const item of this.queued) {
      item.cid = cid;
    }
    this.retryCount = 0;
    this.clearRetryTimer();
    this.markDirty('context_update_cid');
    if (this.queued.length > 0 && !this.inFlight) {
      this.scheduleFlush();
    }
  }

  /** Returns true only when the item was accepted into the queue. */
  enqueue(item: DetectionRequestItem): boolean {
    if (this.disposed) {
      this.stats.dropped.disposed += 1;
      this.markDirty('drop_disposed');
      return false;
    }
    if (!this.matchesContext(item)) {
      this.stats.dropped.context_mismatch += 1;
      this.markDirty('drop_context');
      return false;
    }

    const text = item.text.trim();
    if (!text) {
      this.stats.dropped.blank_text += 1;
      this.markDirty('drop_blank');
      return false;
    }
    if (text.length > this.options.maxTextLength) {
      this.stats.dropped.too_long += 1;
      this.markDirty('drop_long');
      return false;
    }
    if (this.sentIds.has(item.client_id) || this.inFlightIds.has(item.client_id)) {
      this.stats.dropped.duplicate_sent += 1;
      this.markDirty('drop_dup_sent');
      return false;
    }
    if (this.queued.some((queued) => queued.client_id === item.client_id)) {
      this.stats.dropped.duplicate_queued += 1;
      this.markDirty('drop_dup_queued');
      return false;
    }

    this.queued.push({
      ...item,
      text,
      ep_id: this.epId,
      cid: this.cid,
    });
    this.stats.enqueued += 1;
    this.markDirty('enqueue');

    if (this.queued.length >= this.options.maxBatchSize) {
      this.clearFlushTimer();
      void this.flush();
      return true;
    }
    this.scheduleFlush();
    return true;
  }

  async flush(): Promise<void> {
    if (this.disposed) return;
    this.clearFlushTimer();
    if (this.inFlight || this.queued.length === 0) return;

    const flushEpId = this.epId;
    const flushCid = this.cid;
    const batch = this.queued.splice(0, this.options.maxBatchSize);
    for (const item of batch) this.inFlightIds.add(item.client_id);
    this.inFlight = true;
    this.stats.flushes += 1;
    this.stats.batchesSent += 1;
    this.markDirty('flush');

    let result: DetectionBatchSenderResult;
    try {
      result = await this.sendBatch(batch);
    } catch {
      result = { ok: false, retryable: true };
    } finally {
      this.inFlight = false;
      for (const item of batch) this.inFlightIds.delete(item.client_id);
    }

    if (this.disposed) return;

    if (flushEpId !== this.epId) {
      // Episode changed while the request was in flight. The hard reset has
      // already cleared this batch; never requeue it into the new episode.
      this.markDirty('stale_response_ep');
      return;
    }

    if (flushCid !== this.cid) {
      // Same episode, but CID resolved/changed while the request was in
      // flight. Ignore the old response and resend the same content with the
      // current CID so it is not silently lost.
      this.requeueFront(batch);
      this.retryCount = 0;
      this.manualRetryRequested = false;
      this.markDirty('stale_response_cid');
      if (this.queued.length > 0) this.scheduleFlush();
      return;
    }

    const manualRetryRequested = this.manualRetryRequested;
    this.manualRetryRequested = false;

    if (result.ok) {
      for (const item of batch) this.sentIds.add(item.client_id);
      this.stats.batchesSucceeded += 1;
      this.stats.itemsSentSuccessfully += batch.length;
      this.retryCount = 0;
      this.markDirty('batch_ok');
      if (this.queued.length > 0) this.scheduleFlush();
      return;
    }

    this.stats.batchesFailed += 1;
    if (!result.retryable) {
      this.stats.batchesFailedNonRetryable += 1;
      this.retryCount = 0;
      this.markDirty('batch_nonretryable');
      // Non-retryable failures (auth/validation/config): keep items eligible
      // for resend after config/context changes. Do not auto-retry, otherwise
      // a persistent 401/403 turns into a retry storm. retryFailed() is called
      // when the token/backend settings change; new enqueues also trigger a
      // normal flush.
      this.requeueFront(batch);
      if (manualRetryRequested && this.queued.length > 0) {
        this.scheduleFlush();
      }
      return;
    }

    this.stats.batchesFailedRetryable += 1;
    this.requeueFront(batch);
    if (this.retryCount >= this.options.maxRetries) {
      this.retryCount = 0;
      this.markDirty('retries_exhausted');
      // Leave items queued; a future enqueue/context update can trigger flush.
      if (manualRetryRequested && this.queued.length > 0) {
        this.scheduleFlush();
      }
      return;
    }

    this.retryCount += 1;
    this.stats.retriesScheduled += 1;
    const delay = this.options.baseRetryDelayMs * 2 ** (this.retryCount - 1);
    this.markDirty('retry_scheduled');
    this.scheduleRetry(delay);
  }

  /** Allow recovery after token/config changes without losing items. */
  retryFailed(): void {
    if (this.disposed) return;
    this.retryCount = 0;
    this.clearRetryTimer();
    this.markDirty('retry_failed_manual');
    if (this.inFlight) {
      // Remember the fix so the current request can requeue and resend as soon
      // as its response arrives.
      this.manualRetryRequested = true;
      return;
    }
    this.manualRetryRequested = false;
    if (this.queued.length > 0) {
      this.scheduleFlush();
    }
  }

  dispose(): void {
    this.disposed = true;
    this.queued.length = 0;
    this.sentIds.clear();
    this.inFlightIds.clear();
    this.manualRetryRequested = false;
    this.clearFlushTimer();
    this.clearRetryTimer();
  }

  getQueueSize(): number {
    return this.queued.length;
  }

  getStats(): Readonly<DetectionBufferStats> {
    return {
      ...this.stats,
      dropped: { ...this.stats.dropped },
    };
  }

  private requeueFront(batch: DetectionRequestItem[]): void {
    for (let i = batch.length - 1; i >= 0; i -= 1) {
      const item = batch[i];
      if (this.sentIds.has(item.client_id)) continue;
      if (this.queued.some((queued) => queued.client_id === item.client_id)) continue;
      // Keep current context ids; stale items are filtered by matchesContext.
      if (!this.matchesContext({ ...item, ep_id: this.epId, cid: this.cid })) continue;
      this.queued.unshift({ ...item, ep_id: this.epId, cid: this.cid });
    }
  }

  private matchesContext(item: DetectionRequestItem): boolean {
    if (this.epId !== null && item.ep_id !== this.epId) return false;
    // CID may be unknown (null) early; do not drop items just because CID was unresolved.
    if (this.cid !== null && item.cid !== null && item.cid !== this.cid) return false;
    return true;
  }

  private scheduleFlush(): void {
    if (this.flushTimer !== null || this.inFlight || this.disposed) return;
    this.flushTimer = setTimeout(() => {
      this.flushTimer = null;
      void this.flush();
    }, this.options.flushDelayMs);
  }

  private scheduleRetry(delayMs: number): void {
    this.clearRetryTimer();
    if (this.disposed) return;
    this.retryTimer = setTimeout(() => {
      this.retryTimer = null;
      void this.flush();
    }, delayMs);
  }

  private clearFlushTimer(): void {
    if (this.flushTimer !== null) {
      clearTimeout(this.flushTimer);
      this.flushTimer = null;
    }
  }

  private clearRetryTimer(): void {
    if (this.retryTimer !== null) {
      clearTimeout(this.retryTimer);
      this.retryTimer = null;
    }
  }

  private markDirty(_reason: string): void {
    void _reason;
    this.statsDirty = true;
    this.maybeLog();
  }

  private maybeLog(): void {
    if (this.options.logIntervalMs <= 0 || !this.statsDirty) return;
    const now = Date.now();
    if (now - this.lastLogAt < this.options.logIntervalMs) return;
    this.lastLogAt = now;
    this.statsDirty = false;
    // No text, no token, no item payloads.
    console.debug('[spoiler-guard][detection-buffer]', {
      ...this.stats,
      queued: this.queued.length,
      inFlight: this.inFlight,
      generation: this.generation,
      hasEp: this.epId !== null,
      hasCid: this.cid !== null,
    });
  }
}

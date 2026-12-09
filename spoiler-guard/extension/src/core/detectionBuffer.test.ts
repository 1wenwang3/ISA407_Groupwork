import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { DetectionRequestItem } from '../shared/api';
import { DetectionBuffer } from './detectionBuffer';

type BatchSender = (items: DetectionRequestItem[]) => Promise<{ ok: boolean; retryable: boolean }>;

function makeItem(
  id: string,
  text = 'text',
  epId = '204577',
  cid: string | null = '36003632',
): DetectionRequestItem {
  return {
    client_id: id,
    client_id_source: 'client_generated',
    source_type: 'comment',
    text,
    ep_id: epId,
    cid,
    collected_at_ms: Date.now(),
  };
}

describe('DetectionBuffer', () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('buffers items and flushes by batch size', async () => {
    const send = vi.fn(async (_items: DetectionRequestItem[]) => {
      void _items;
      return { ok: true, retryable: false };
    });
    const buffer = new DetectionBuffer(send, { maxBatchSize: 2, flushDelayMs: 1000 });

    buffer.setContext('204577', '36003632');
    buffer.enqueue(makeItem('1'));
    buffer.enqueue(makeItem('2'));

    await vi.runAllTimersAsync();

    expect(send).toHaveBeenCalledTimes(1);
    const firstBatch = send.mock.calls[0]?.[0] ?? [];
    expect(firstBatch).toHaveLength(2);
    buffer.dispose();
  });

  it('flushes after delay when batch is not full', async () => {
    const send = vi.fn(async () => ({ ok: true, retryable: false }));
    const buffer = new DetectionBuffer(send, { maxBatchSize: 5, flushDelayMs: 500 });

    buffer.setContext('204577', '36003632');
    buffer.enqueue(makeItem('1'));

    await vi.advanceTimersByTimeAsync(499);
    expect(send).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(2);

    expect(send).toHaveBeenCalledTimes(1);
    buffer.dispose();
  });

  it('dedupes items with same client_id', async () => {
    const send = vi.fn(async (_items: DetectionRequestItem[]) => {
      void _items;
      return { ok: true, retryable: false };
    });
    const buffer = new DetectionBuffer(send, { maxBatchSize: 5, flushDelayMs: 100 });

    buffer.setContext('204577', '36003632');
    buffer.enqueue(makeItem('same'));
    buffer.enqueue(makeItem('same'));

    await vi.advanceTimersByTimeAsync(200);

    expect(send).toHaveBeenCalledTimes(1);
    const firstBatch = send.mock.calls[0]?.[0] ?? [];
    expect(firstBatch).toHaveLength(1);
    buffer.dispose();
  });

  it('keeps permanent dedupe only after a successful send', async () => {
    const send = vi.fn(async () => ({ ok: true, retryable: false }));
    const buffer = new DetectionBuffer(send, { maxBatchSize: 5, flushDelayMs: 10 });

    buffer.setContext('204577', '36003632');
    buffer.enqueue(makeItem('done'));
    await vi.advanceTimersByTimeAsync(20);
    expect(send).toHaveBeenCalledTimes(1);

    buffer.enqueue(makeItem('done'));
    await vi.advanceTimersByTimeAsync(100);
    expect(send).toHaveBeenCalledTimes(1);
    expect(buffer.getStats().dropped.duplicate_sent).toBe(1);
    buffer.dispose();
  });

  it('retries retryable failures with backoff and eventually sends', async () => {
    const send = vi
      .fn<BatchSender>()
      .mockResolvedValueOnce({ ok: false, retryable: true })
      .mockResolvedValueOnce({ ok: true, retryable: false });
    const buffer = new DetectionBuffer(send, {
      maxBatchSize: 2,
      flushDelayMs: 10,
      maxRetries: 2,
      baseRetryDelayMs: 100,
    });

    buffer.setContext('204577', '36003632');
    buffer.enqueue(makeItem('1'));
    await vi.advanceTimersByTimeAsync(20);
    expect(send).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(100);
    expect(send).toHaveBeenCalledTimes(2);
    buffer.dispose();
  });

  it('does not auto-retry non-retryable failures, then resends after config fix', async () => {
    const send = vi
      .fn<BatchSender>()
      .mockResolvedValueOnce({ ok: false, retryable: false })
      .mockResolvedValueOnce({ ok: true, retryable: false });
    const buffer = new DetectionBuffer(send, {
      maxBatchSize: 2,
      flushDelayMs: 10,
      maxRetries: 3,
      baseRetryDelayMs: 100,
      logIntervalMs: 0,
    });

    buffer.setContext('204577', '36003632');
    buffer.enqueue(makeItem('1'));
    await vi.advanceTimersByTimeAsync(20);
    expect(send).toHaveBeenCalledTimes(1);
    expect(buffer.getQueueSize()).toBe(1);

    // A persistent 401/403/config failure must not spin-retry on its own.
    await vi.advanceTimersByTimeAsync(1_000);
    expect(send).toHaveBeenCalledTimes(1);
    expect(buffer.getQueueSize()).toBe(1);

    buffer.retryFailed();
    await vi.advanceTimersByTimeAsync(20);
    expect(send).toHaveBeenCalledTimes(2);
    expect(buffer.getQueueSize()).toBe(0);
    expect(buffer.getStats().itemsSentSuccessfully).toBe(1);
    buffer.dispose();
  });

  it('can resend the same id after auth failure once settings are fixed', async () => {
    const send = vi
      .fn<BatchSender>()
      .mockResolvedValueOnce({ ok: false, retryable: false })
      .mockResolvedValueOnce({ ok: true, retryable: false });
    const buffer = new DetectionBuffer(send, {
      maxBatchSize: 1,
      flushDelayMs: 10,
      maxRetries: 0,
      baseRetryDelayMs: 50,
      logIntervalMs: 0,
    });

    buffer.setContext('204577', '36003632');
    buffer.enqueue(makeItem('same-id', 'same text'));
    await vi.advanceTimersByTimeAsync(20);
    expect(send).toHaveBeenCalledTimes(1);

    buffer.retryFailed();
    await vi.advanceTimersByTimeAsync(20);
    expect(send).toHaveBeenCalledTimes(2);

    const firstBatch = send.mock.calls[0]?.[0] ?? [];
    const secondBatch = send.mock.calls[1]?.[0] ?? [];
    expect(firstBatch[0]?.client_id).toBe('same-id');
    expect(secondBatch[0]?.client_id).toBe('same-id');
    expect(buffer.getStats().itemsSentSuccessfully).toBe(1);
    buffer.dispose();
  });

  it('resends when the config fix arrives while a failing request is in flight', async () => {
    let resolveFirst: ((value: { ok: boolean; retryable: boolean }) => void) | undefined;
    const send = vi
      .fn<BatchSender>()
      .mockImplementationOnce(
        () =>
          new Promise<{ ok: boolean; retryable: boolean }>((resolve) => {
            resolveFirst = resolve;
          }),
      )
      .mockResolvedValueOnce({ ok: true, retryable: false });
    const buffer = new DetectionBuffer(send, {
      maxBatchSize: 2,
      flushDelayMs: 10,
      logIntervalMs: 0,
    });

    buffer.setContext('204577', '36003632');
    buffer.enqueue(makeItem('1'));
    await vi.advanceTimersByTimeAsync(20);
    expect(send).toHaveBeenCalledTimes(1);

    // Token saved while the 401 request is still in flight.
    buffer.retryFailed();
    resolveFirst?.({ ok: false, retryable: false });
    await vi.advanceTimersByTimeAsync(20);

    expect(send).toHaveBeenCalledTimes(2);
    expect(buffer.getQueueSize()).toBe(0);
    expect(buffer.getStats().itemsSentSuccessfully).toBe(1);
    buffer.dispose();
  });

  it('keeps pending items when cid resolves from null to a value', async () => {
    const send = vi.fn(async (_items: DetectionRequestItem[]) => {
      void _items;
      return { ok: true, retryable: false };
    });
    const buffer = new DetectionBuffer(send, { maxBatchSize: 5, flushDelayMs: 10 });

    buffer.setContext('204577', null);
    buffer.enqueue(makeItem('1', 'text', '204577', null));
    buffer.setContext('204577', '36003632');

    await vi.advanceTimersByTimeAsync(20);

    expect(send).toHaveBeenCalledTimes(1);
    const firstBatch = send.mock.calls[0]?.[0] ?? [];
    expect(firstBatch).toHaveLength(1);
    expect(firstBatch[0]?.cid).toBe('36003632');
    expect(buffer.getStats().itemsSentSuccessfully).toBe(1);
    buffer.dispose();
  });

  it('requeues an in-flight batch when cid changes and resends with the new cid', async () => {
    let resolveFirst: ((value: { ok: boolean; retryable: boolean }) => void) | undefined;
    const send = vi
      .fn<BatchSender>()
      .mockImplementationOnce(
        () =>
          new Promise<{ ok: boolean; retryable: boolean }>((resolve) => {
            resolveFirst = resolve;
          }),
      )
      .mockResolvedValueOnce({ ok: true, retryable: false });
    const buffer = new DetectionBuffer(send, { maxBatchSize: 5, flushDelayMs: 10 });

    buffer.setContext('204577', null);
    buffer.enqueue(makeItem('1', 'text', '204577', null));
    await vi.advanceTimersByTimeAsync(20);
    expect(send).toHaveBeenCalledTimes(1);

    buffer.setContext('204577', '36003632');
    resolveFirst?.({ ok: true, retryable: false });
    await vi.advanceTimersByTimeAsync(20);

    expect(send).toHaveBeenCalledTimes(2);
    const secondBatch = send.mock.calls[1]?.[0] ?? [];
    expect(secondBatch).toHaveLength(1);
    expect(secondBatch[0]?.client_id).toBe('1');
    expect(secondBatch[0]?.cid).toBe('36003632');
    expect(buffer.getStats().itemsSentSuccessfully).toBe(1);
    buffer.dispose();
  });

  it('drops queued items on episode switch', async () => {
    const send = vi.fn(async () => ({ ok: true, retryable: false }));
    const buffer = new DetectionBuffer(send, { maxBatchSize: 5, flushDelayMs: 500 });

    buffer.setContext('204577', '36003632');
    buffer.enqueue(makeItem('1', 'text', '204577'));
    buffer.setContext('204578', '36003633');
    await vi.advanceTimersByTimeAsync(600);

    expect(send).not.toHaveBeenCalled();
    expect(buffer.getQueueSize()).toBe(0);
    buffer.dispose();
  });

  it('ignores items that do not match current context', async () => {
    const send = vi.fn(async () => ({ ok: true, retryable: false }));
    const buffer = new DetectionBuffer(send, { maxBatchSize: 5, flushDelayMs: 100 });

    buffer.setContext('204577', '36003632');
    buffer.enqueue(makeItem('1', 'text', '999999'));
    await vi.advanceTimersByTimeAsync(200);

    expect(send).not.toHaveBeenCalled();
    buffer.dispose();
  });
});

import { describe, expect, it } from 'vitest';
import { decideMask } from './detectionDecision';
import type { DetectionResult } from '../shared/api';

function result(overrides: Partial<DetectionResult> = {}): DetectionResult {
  return {
    client_content_id: 'c1',
    is_spoiler: true,
    spoiler_time_ms: 120_000,
    confidence: 0.95,
    status: 'ok',
    error: null,
    reason: null,
    ...overrides,
  };
}

describe('decideMask', () => {
  it('masks when spoiler is ahead of current time', () => {
    expect(decideMask(result(), 60_000)).toEqual({
      shouldMask: true,
      reason: 'spoiler_ahead',
    });
  });

  it('does not mask when playback has reached spoiler time', () => {
    expect(decideMask(result({ spoiler_time_ms: 60_000 }), 60_000)).toEqual({
      shouldMask: false,
      reason: 'already_reached',
    });
  });

  it('does not mask within tolerance window', () => {
    expect(decideMask(result({ spoiler_time_ms: 62_000 }), 60_000)).toEqual({
      shouldMask: false,
      reason: 'already_reached',
    });
  });

  it('does not mask pending/unsupported/error statuses', () => {
    expect(decideMask(result({ status: 'pending' }), 0).shouldMask).toBe(false);
    expect(decideMask(result({ status: 'unsupported' }), 0).shouldMask).toBe(false);
    expect(decideMask(result({ status: 'error' }), 0).shouldMask).toBe(false);
  });

  it('does not mask when spoiler time is missing', () => {
    expect(decideMask(result({ spoiler_time_ms: null }), 0)).toEqual({
      shouldMask: false,
      reason: 'missing_spoiler_time',
    });
  });

  it('does not mask when confidence is below threshold', () => {
    expect(decideMask(result({ confidence: 0.5 }), 0)).toEqual({
      shouldMask: false,
      reason: 'low_confidence',
    });
  });
});

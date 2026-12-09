import type { DetectionResult } from '../shared/api';

export interface DetectionDecision {
  shouldMask: boolean;
  reason: string;
}

export const SPOILER_TIME_TOLERANCE_MS = 3000;
export const MIN_CONFIDENCE_TO_MASK = 0.8;

/**
 * C 线（进度感知）返回的 confidence 是「匹配到的剧情阶段相似度」，
 * 不是校准过的概率，量级小得多，所以遮罩阈值单独设，与后端的
 * stage_min_similarity 对齐（0.15）。两个阈值不要混用。
 */
export const MIN_STAGE_MATCH_TO_MASK = 0.15;

export function decideMask(
  result: DetectionResult,
  currentTimeMs: number,
  options?: {
    toleranceMs?: number;
    minConfidence?: number;
  },
): DetectionDecision {
  const toleranceMs = options?.toleranceMs ?? SPOILER_TIME_TOLERANCE_MS;
  const minConfidence = options?.minConfidence ?? MIN_CONFIDENCE_TO_MASK;

  if (result.status !== 'ok') {
    return { shouldMask: false, reason: `status_${result.status}` };
  }
  if (!result.is_spoiler) {
    return { shouldMask: false, reason: 'not_spoiler' };
  }
  if (result.spoiler_time_ms === null || !Number.isFinite(result.spoiler_time_ms)) {
    return { shouldMask: false, reason: 'missing_spoiler_time' };
  }
  if (result.confidence < minConfidence) {
    return { shouldMask: false, reason: 'low_confidence' };
  }
  if (result.spoiler_time_ms <= currentTimeMs + toleranceMs) {
    return { shouldMask: false, reason: 'already_reached' };
  }

  return { shouldMask: true, reason: 'spoiler_ahead' };
}

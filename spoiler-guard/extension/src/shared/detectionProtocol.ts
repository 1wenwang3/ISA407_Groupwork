import type {
  BatchDetectionRequest,
  BatchDetectionResponse,
  DetectionRequestItem,
  DetectionResult,
} from './api';

export const MSG_DETECTION_BATCH = 'spoiler-guard:detection-batch';

export interface DetectionBatchPayload extends BatchDetectionRequest {
  generation: number;
  epId: string | null;
  cid: string | null;
}

export interface DetectionBatchMessage {
  type: typeof MSG_DETECTION_BATCH;
  payload: DetectionBatchPayload;
}

export interface DetectionBatchSuccess {
  ok: true;
  response: BatchDetectionResponse;
}

export interface DetectionBatchFailure {
  ok: false;
  error: string;
  status?: number;
  retryable: boolean;
}

export type DetectionBatchResponse = DetectionBatchSuccess | DetectionBatchFailure;

export function isDetectionBatchMessage(value: unknown): value is DetectionBatchMessage {
  return (
    typeof value === 'object' &&
    value !== null &&
    (value as { type?: unknown }).type === MSG_DETECTION_BATCH
  );
}

export type { DetectionRequestItem, DetectionResult };
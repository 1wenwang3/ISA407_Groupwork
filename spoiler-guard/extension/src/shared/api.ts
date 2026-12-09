export interface HealthResponse {
  status: 'ok';
  service: string;
  version: string;
  timestamp: string;
}

export type DetectionSourceType = 'comment' | 'reply' | 'danmaku';

export type DetectionStatus = 'pending' | 'unsupported' | 'ok' | 'error' | 'invalid';

export type ClientIdSource = 'bilibili_comment_id' | 'client_generated';

export interface DetectionRequestItem {
  client_id: string;
  client_id_source: ClientIdSource;
  source_type: DetectionSourceType;
  text: string;
  ep_id: string | null;
  cid: string | null;
  collected_at_ms: number;
  /** 这条内容出现时观众播到的位置（毫秒）。秒级进度判定要用它。 */
  video_time_ms?: number | null;
}

export interface BatchDetectionRequest {
  items: DetectionRequestItem[];
  /** 观众当前在看第几集（1 起）。缺省时后端只返回 pending。 */
  episode_no?: number | null;
}

export interface DetectionResult {
  client_content_id: string;
  is_spoiler: boolean;
  spoiler_time_ms: number | null;
  confidence: number;
  status: DetectionStatus;
  error: string | null;
  reason: string | null;
}

export interface BatchDetectionResponse {
  results: DetectionResult[];
  processed_count: number;
  pending_count: number;
  unsupported_count: number;
  error_count: number;
}

export const DEFAULT_BACKEND_URL = 'http://127.0.0.1:8000';

import {
  DEFAULT_BACKEND_URL,
  type BatchDetectionRequest,
  type BatchDetectionResponse,
  type HealthResponse,
} from '../shared/api';

export async function getHealth(baseUrl = DEFAULT_BACKEND_URL): Promise<HealthResponse> {
  const res = await fetch(`${baseUrl}/health`, { method: 'GET' });
  if (!res.ok) throw new Error(`Health check failed: ${res.status}`);
  return (await res.json()) as HealthResponse;
}

export interface DetectionRequestOptions {
  baseUrl?: string;
  token: string;
  timeoutMs?: number;
}

export class BackendRequestError extends Error {
  constructor(
    message: string,
    public readonly status: number | null,
    public readonly retryable: boolean,
  ) {
    super(message);
    this.name = 'BackendRequestError';
  }
}

export async function postBatchDetection(
  payload: BatchDetectionRequest,
  options: DetectionRequestOptions,
): Promise<BatchDetectionResponse> {
  const baseUrl = (options.baseUrl ?? DEFAULT_BACKEND_URL).replace(/\/$/, '');
  const controller = new AbortController();
  const timeoutMs = options.timeoutMs ?? 10_000;
  const timeout = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const res = await fetch(`${baseUrl}/api/v1/detect/batch`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Local-Token': options.token,
      },
      body: JSON.stringify(payload),
      signal: controller.signal,
    });

    if (!res.ok) {
      const retryable = res.status >= 500 || res.status === 429;
      throw new BackendRequestError(
        `Detection request failed: ${res.status}`,
        res.status,
        retryable,
      );
    }

    return (await res.json()) as BatchDetectionResponse;
  } catch (error) {
    if (error instanceof BackendRequestError) throw error;
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw new BackendRequestError('Detection request timed out', null, true);
    }
    throw new BackendRequestError('Detection request failed', null, true);
  } finally {
    clearTimeout(timeout);
  }
}


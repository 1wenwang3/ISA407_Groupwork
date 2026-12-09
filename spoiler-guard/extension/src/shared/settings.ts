export const STORAGE_KEYS = {
  backendUrl: 'local:backendUrl',
  localToken: 'local:localToken',
  episodeMap: 'local:episodeMap',
} as const;

export const DEFAULT_BACKEND_URL = 'http://127.0.0.1:8000';

export async function getBackendUrl(): Promise<string> {
  const value = await storage.getItem<string>(STORAGE_KEYS.backendUrl);
  const trimmed = typeof value === 'string' ? value.trim() : '';
  return trimmed || DEFAULT_BACKEND_URL;
}

export async function getLocalToken(): Promise<string | null> {
  const value = await storage.getItem<string>(STORAGE_KEYS.localToken);
  const trimmed = typeof value === 'string' ? value.trim() : '';
  return trimmed || null;
}

export async function setBackendUrl(url: string): Promise<void> {
  await storage.setItem(STORAGE_KEYS.backendUrl, url.trim());
}

export async function setLocalToken(token: string): Promise<void> {
  await storage.setItem(STORAGE_KEYS.localToken, token.trim());
}

/**
 * bilibili 的 ep_id 和「第几集」没有可推导的关系，必须显式配置。
 * 存储格式："227801=1,227802=2" 这类逗号/换行分隔的键值对，也接受 JSON 对象。
 */
export async function getEpisodeMap(): Promise<Record<string, number>> {
  const raw = await storage.getItem<string>(STORAGE_KEYS.episodeMap);
  return parseEpisodeMap(typeof raw === 'string' ? raw : '');
}

export async function setEpisodeMap(raw: string): Promise<void> {
  await storage.setItem(STORAGE_KEYS.episodeMap, raw.trim());
}

export function parseEpisodeMap(raw: string): Record<string, number> {
  const result: Record<string, number> = {};
  const trimmed = raw.trim();
  if (!trimmed) return result;
  if (trimmed.startsWith('{')) {
    try {
      const parsed = JSON.parse(trimmed) as Record<string, unknown>;
      for (const [key, value] of Object.entries(parsed)) {
        const num = Number(value);
        if (key.trim() && Number.isInteger(num) && num > 0) result[key.trim()] = num;
      }
    } catch {
      return result;
    }
    return result;
  }
  for (const chunk of trimmed.split(/[,;\n]/)) {
    const [key, value] = chunk.split('=');
    const num = Number(value);
    if (key?.trim() && Number.isInteger(num) && num > 0) result[key.trim()] = num;
  }
  return result;
}

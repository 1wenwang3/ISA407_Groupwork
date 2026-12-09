const BANGUMI_EP_PATH = /^\/bangumi\/play\/ep(\d+)\/?$/;

export function parseBangumiEpIdFromUrl(input: string): string | null {
  try {
    const url = new URL(input);
    const match = BANGUMI_EP_PATH.exec(url.pathname);
    return match?.[1] ?? null;
  } catch {
    return null;
  }
}

export function isBangumiEpPage(input: string): boolean {
  return parseBangumiEpIdFromUrl(input) !== null;
}

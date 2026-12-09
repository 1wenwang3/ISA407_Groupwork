/**
 * bilibili 的 ep_id（如 227801）与「第几集」之间没有可推导关系，
 * 只能用配置表映射。取不到时返回 null，让后端走 pending（宁可不遮也不错遮）。
 */
export function resolveEpisodeNo(
  epId: string | null,
  map: Record<string, number>,
): number | null {
  if (!epId) return null;
  const value = map[epId];
  return Number.isInteger(value) && (value as number) > 0 ? (value as number) : null;
}
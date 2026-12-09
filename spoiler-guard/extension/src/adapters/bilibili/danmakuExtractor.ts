import { queryAllFrom, queryDeep } from '../../shared/domQuery';
import type { DanmakuType } from './danmakuTypes';

// Selectors below come from docs/bilibili-dom-notes.md section 3.
// BAS / CMD / advanced danmaku containers are deliberately not queried.

// 容器类名在 B 站几版播放器之间改过名（render-dm-wrap / dm-wrap / mask-wrap），
// 单一选择器一旦对不上就整页采不到弹幕，所以按优先级逐个试，最后从行容器反推。
const CONTAINER_SELECTORS = [
  '.bpx-player-render-dm-wrap',
  '.bpx-player-dm-wrap',
  '.bpx-player-dm-mask-wrap',
] as const;

export function findDanmakuContainer(): Element | null {
  for (const selector of CONTAINER_SELECTORS) {
    const found = document.querySelector(selector);
    if (found) return found;
  }
  // 兜底 1：弹幕行一定在某个行容器里，往上取一层就是可扫描的范围。
  const row = document.querySelector('.bpx-player-row-dm-wrap');
  if (row?.parentElement) return row.parentElement;
  // 兜底 2：连行容器都没有时，退到整个 document.body。
  // 宁可多扫一些节点，也不要因为一个类名改版就整页失效。
  return document.body ?? queryDeep(document, '.bpx-player-render-dm-wrap');
}

export function findDanmakuNodes(container: Element | null): Element[] {
  if (!container) return [];

  const nodes: Element[] = [];
  const seen = new Set<Element>();

  // Confirmed path: .bpx-player-dm-mask-wrap > .bpx-player-row-dm-wrap > .bili-danmaku-x-dm
  for (const mask of queryAllFrom(container, '.bpx-player-dm-mask-wrap')) {
    for (const row of queryAllFrom(mask, '.bpx-player-row-dm-wrap')) {
      for (const node of queryAllFrom(row, '.bili-danmaku-x-dm')) {
        if (!seen.has(node)) {
          seen.add(node);
          nodes.push(node);
        }
      }
    }
  }

  // Fallback stays inside the confirmed normal-render container and the
  // confirmed node class; it only covers minor row-wrapper differences.
  if (nodes.length === 0) {
    return queryAllFrom(container, '.bili-danmaku-x-dm');
  }
  return nodes;
}

export function extractDanmakuText(node: Element): string {
  try {
    return (node.textContent ?? '').trim();
  } catch {
    return '';
  }
}

export function classifyDanmaku(node: Element): DanmakuType {
  let classes: string[] = [];
  try {
    classes = (node.getAttribute('class') ?? '').split(/\s+/).filter(Boolean);
  } catch {
    return 'unknown';
  }
  if (classes.includes('bili-danmaku-x-roll')) return 'roll';
  if (classes.includes('bili-danmaku-x-center')) return 'center';
  return 'unknown';
}

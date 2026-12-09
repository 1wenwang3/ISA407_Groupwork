/** Defensive DOM query helpers shared by the Bilibili page adapters. */

interface HasShadowRoot {
  shadowRoot?: ShadowRoot | null;
}

export function getOpenShadowRoot(element: Element | null | undefined): ShadowRoot | null {
  if (!element) return null;
  try {
    return (element as Element & HasShadowRoot).shadowRoot ?? null;
  } catch {
    return null;
  }
}

export function queryFrom(root: ParentNode | null | undefined, selector: string): Element | null {
  if (!root) return null;
  try {
    return root.querySelector(selector);
  } catch {
    return null;
  }
}

export function queryAllFrom(root: ParentNode | null | undefined, selector: string): Element[] {
  if (!root) return [];
  try {
    return Array.from(root.querySelectorAll(selector));
  } catch {
    return [];
  }
}

/**
 * Searches light DOM first, then descends into open shadow roots of custom
 * elements. Depth-limited because this is only used when a root was not
 * found directly; it must not turn into a full-page traversal on every scan.
 */
export function queryDeep(
  root: ParentNode | null | undefined,
  selector: string,
  maxDepth = 4,
): Element | null {
  const direct = queryFrom(root, selector);
  if (direct) return direct;
  if (!root || maxDepth <= 0) return null;

  for (const candidate of queryAllFrom(root, '*')) {
    if (!candidate.tagName.includes('-')) continue;
    const shadow = getOpenShadowRoot(candidate);
    if (!shadow) continue;
    const found = queryDeep(shadow, selector, maxDepth - 1);
    if (found) return found;
  }
  return null;
}

import { getOpenShadowRoot, queryAllFrom, queryFrom } from '../../shared/domQuery';
import type { CommentExtractedFields } from './commentTypes';

// All selectors below come from docs/bilibili-dom-notes.md section 2.
// No selector is inferred for structures that were not observed.

export function findCommentHost(): Element | null {
  const module = queryFrom(document, '#comment-module');
  const body = queryFrom(module, '#comment-body');
  return queryFrom(body, 'bili-comments');
}

export function findCommentFeed(host: Element | null): Element | null {
  const contents = queryFrom(getOpenShadowRoot(host), '#contents');
  return queryFrom(contents, '#feed');
}

export function findMainRenderers(feed: Element | null): Element[] {
  const renderers: Element[] = [];
  const seen = new Set<Element>();
  for (const thread of queryAllFrom(feed, 'bili-comment-thread-renderer')) {
    for (const renderer of queryAllFrom(thread, 'bili-comment-renderer')) {
      if (!seen.has(renderer)) {
        seen.add(renderer);
        renderers.push(renderer);
      }
    }
  }
  return renderers;
}

export function findRepliesRenderer(mainRenderer: Element | null): Element | null {
  // The notes list #replies under bili-comment-renderer without stating
  // whether it lives in light DOM or in the renderer's shadow root.
  // Check the confirmed shadow root first, then fall back to light DOM.
  const replies =
    queryFrom(getOpenShadowRoot(mainRenderer), '#replies') ??
    queryFrom(mainRenderer, '#replies');
  const container = queryFrom(replies, '#reply-container');
  return queryFrom(container, 'bili-comment-replies-renderer');
}

export function findReplyRenderers(repliesRenderer: Element | null): Element[] {
  const shadow = getOpenShadowRoot(repliesRenderer);
  const expanderContents =
    queryFrom(shadow, '#expander-contents') ?? queryFrom(shadow, '#expander');
  return queryAllFrom(expanderContents, 'bili-comment-reply-renderer');
}

const RICH_TEXT_ALLOWED_TAGS = new Set(['SPAN', 'BR']);

interface RichTextResult {
  text: string;
  contentStatus: CommentExtractedFields['contentStatus'];
}

function extractRichText(renderer: Element): RichTextResult {
  // For main comments the notes place bili-rich-text in div#content;
  // for replies it is in div#main. Querying the renderer shadowRoot covers both.
  const richText = queryFrom(getOpenShadowRoot(renderer), 'bili-rich-text');
  if (!richText) {
    return { text: '', contentStatus: 'extract_failed' };
  }

  const contents = queryFrom(getOpenShadowRoot(richText), 'p#contents');
  if (!contents) {
    return { text: '', contentStatus: 'extract_failed' };
  }

  let hasUnsupportedRichContent = false;
  for (const child of queryAllFrom(contents, '*')) {
    if (!RICH_TEXT_ALLOWED_TAGS.has(child.tagName)) {
      hasUnsupportedRichContent = true;
      break;
    }
  }

  const text = (contents.textContent ?? '').trim();
  if (!text && !hasUnsupportedRichContent) {
    return { text: '', contentStatus: 'empty' };
  }

  return {
    text,
    contentStatus: hasUnsupportedRichContent ? 'rich_unsupported' : 'text',
  };
}

/**
 * Main comment nickname path is confirmed in the notes. Reply nickname's
 * final text node is NOT confirmed, so the reply path is defensive:
 * #user-name > a, then #user-name text, then #info text.
 */
function extractAuthor(renderer: Element): string | null {
  const userInfo =
    queryFrom(getOpenShadowRoot(renderer), 'bili-comment-user-info') ??
    queryFrom(renderer, 'bili-comment-user-info');
  if (!userInfo) return null;

  const infoShadow = getOpenShadowRoot(userInfo);
  const userName = queryFrom(infoShadow, '#user-name');
  const anchor = queryFrom(userName, 'a');

  const candidate =
    (anchor?.textContent ?? '').trim() ||
    (userName?.textContent ?? '').trim() ||
    (queryFrom(infoShadow, '#info')?.textContent ?? '').trim();

  return candidate || null;
}

/**
 * No stable comment ID extraction was verified in the real page.
 * Only an explicitly named numeric attribute is accepted; nothing is
 * synthesised from node identity, text or position.
 */
function extractCommentId(renderer: Element): string | null {
  let raw: string | null = null;
  try {
    raw = renderer.getAttribute('data-rpid') ?? renderer.getAttribute('data-comment-id');
  } catch {
    return null;
  }
  const value = raw?.trim() ?? '';
  return /^\d{1,20}$/.test(value) ? value : null;
}

export function extractCommentFields(
  renderer: Element,
  parentCommentId: string | null,
): CommentExtractedFields & { commentId: string | null; parentCommentId: string | null } {
  const richText = extractRichText(renderer);
  return {
    ...richText,
    author: extractAuthor(renderer),
    commentId: extractCommentId(renderer),
    parentCommentId,
  };
}

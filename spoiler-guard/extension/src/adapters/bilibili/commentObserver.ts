import {
  findCommentFeed,
  findCommentHost,
  findMainRenderers,
  findReplyRenderers,
  findRepliesRenderer,
  extractCommentFields,
} from './commentExtractor';
import { getOpenShadowRoot } from '../../shared/domQuery';
import {
  toSerializableComment,
  type CollectedComment,
  type CommentCollectedEvent,
  type CommentChangeKind,
} from './commentTypes';

const SCAN_DELAY_MS = 120;

export const COMMENT_EVENT_NAME = 'spoiler-guard:comments';
export const COMMENT_RESET_EVENT_NAME = 'spoiler-guard:comments-reset';

const OBSERVER_OPTIONS: MutationObserverInit = {
  childList: true,
  subtree: true,
  characterData: true,
  attributes: true,
  attributeFilter: ['data-rpid', 'data-comment-id'],
};

type CommentListener = (event: CommentCollectedEvent) => void;

interface SignatureRecord {
  signature: string;
}

function buildSignature(comment: CollectedComment): string {
  return [
    comment.type,
    comment.text,
    comment.author ?? '',
    comment.commentId ?? '',
    comment.parentCommentId ?? '',
    comment.contentStatus,
  ].join('\u001f');
}

/**
 * Collects main comments and replies from the confirmed bangumi comment DOM.
 * It only reads nodes; it never writes to the page DOM.
 */
export class BilibiliCommentCollector {
  private started = false;
  private epId: string | null = null;
  private generation = 0;

  private listeners = new Set<CommentListener>();
  private observers = new Set<MutationObserver>();
  private observedRoots = new Set<Node>();
  private lastByElement = new WeakMap<Element, SignatureRecord>();
  private comments = new Map<Element, CollectedComment>();
  private scanTimer: ReturnType<typeof setTimeout> | null = null;

  start(): void {
    if (this.started) return;
    this.started = true;
    this.generation += 1;
    this.ensureObservers();
    this.scan();
  }

  stop(): void {
    if (!this.started) return;
    this.started = false;
    this.generation += 1;
    this.clearScanTimer();
    this.disconnectObservers();
  }

  /**
   * Called when T1-A reports a different ep_id. Old observers and all
   * temporary node-to-comment state are discarded before rebinding.
   */
  reset(epId: string | null): void {
    this.epId = epId;
    this.generation += 1;
    this.clearScanTimer();
    this.disconnectObservers();
    this.lastByElement = new WeakMap<Element, SignatureRecord>();
    this.comments.clear();

    try {
      document.dispatchEvent(
        new CustomEvent(COMMENT_RESET_EVENT_NAME, {
          detail: { epId },
        }),
      );
    } catch {
      // Event dispatch is diagnostics only; collection must still work.
    }

    if (this.started) {
      this.ensureObservers();
      this.scan();
    }
  }

  subscribe(listener: CommentListener): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  getEpId(): string | null {
    return this.epId;
  }

  getComments() {
    return Array.from(this.comments.values()).map(toSerializableComment);
  }

  private onDomChange = (): void => {
    if (!this.started) return;
    this.scheduleScan();
  };

  private scheduleScan(): void {
    if (this.scanTimer !== null) return;
    this.scanTimer = setTimeout(() => {
      this.scanTimer = null;
      if (!this.started) return;
      this.scan();
    }, SCAN_DELAY_MS);
  }

  private clearScanTimer(): void {
    if (this.scanTimer !== null) {
      clearTimeout(this.scanTimer);
      this.scanTimer = null;
    }
  }

  private observeRoot(root: Node | null | undefined): void {
    if (!root || this.observedRoots.has(root)) return;
    try {
      const observer = new MutationObserver(this.onDomChange);
      observer.observe(root, OBSERVER_OPTIONS);
      this.observedRoots.add(root);
      this.observers.add(observer);
    } catch {
      // A root that cannot be observed is simply skipped.
    }
  }

  private disconnectObservers(): void {
    for (const observer of this.observers) {
      try {
        observer.disconnect();
      } catch {
        // Ignore observers already disconnected by the page.
      }
    }
    this.observers.clear();
    this.observedRoots.clear();
  }

  /**
   * MutationObserver does not cross shadow boundaries, so each confirmed
   * open shadow root needs its own observer. Only comment subtrees are used.
   */
  private ensureObservers(): void {
    this.observeRoot(document.documentElement);

    const host = findCommentHost();
    if (!host) return;
    this.observeRoot(host);
    this.observeRoot(getOpenShadowRoot(host));

    const feed = findCommentFeed(host);
    if (!feed) return;
    this.observeRoot(feed);

    for (const mainRenderer of findMainRenderers(feed)) {
      this.observeRoot(mainRenderer);
      this.observeRoot(getOpenShadowRoot(mainRenderer));

      const repliesRenderer = findRepliesRenderer(mainRenderer);
      if (!repliesRenderer) continue;
      this.observeRoot(repliesRenderer);
      this.observeRoot(getOpenShadowRoot(repliesRenderer));

      for (const replyRenderer of findReplyRenderers(repliesRenderer)) {
        this.observeRoot(replyRenderer);
        this.observeRoot(getOpenShadowRoot(replyRenderer));
      }
    }
  }

  private scan(): void {
    const generation = this.generation;
    if (!this.started || generation !== this.generation) return;

    const host = findCommentHost();
    if (!host) return;
    const feed = findCommentFeed(host);
    if (!feed) return;

    for (const mainRenderer of findMainRenderers(feed)) {
      this.collectElement(mainRenderer, 'main', null, generation);

      const repliesRenderer = findRepliesRenderer(mainRenderer);
      if (!repliesRenderer) continue;
      const parentCommentId = this.comments.get(mainRenderer)?.commentId ?? null;
      for (const replyRenderer of findReplyRenderers(repliesRenderer)) {
        this.collectElement(replyRenderer, 'reply', parentCommentId, generation);
      }
    }

    if (generation === this.generation) {
      this.ensureObservers();
    }
  }

  private collectElement(
    element: Element,
    type: CollectedComment['type'],
    parentCommentId: string | null,
    generation: number,
  ): void {
    const fields = extractCommentFields(element, parentCommentId);
    const comment: CollectedComment = {
      ...fields,
      type,
      collectedAt: Date.now(),
      element,
    };

    const signature = buildSignature(comment);
    const previous = this.lastByElement.get(element);
    if (previous?.signature === signature) return;

    this.lastByElement.set(element, { signature });
    this.comments.set(element, comment);

    if (!this.started || generation !== this.generation) return;

    const kind: CommentChangeKind = previous ? 'updated' : 'added';
    const event: CommentCollectedEvent = { kind, comment };
    this.emit(event);
  }

  private emit(event: CommentCollectedEvent): void {
    try {
      document.dispatchEvent(
        new CustomEvent(COMMENT_EVENT_NAME, {
          detail: {
            kind: event.kind,
            comment: toSerializableComment(event.comment),
          },
        }),
      );
    } catch {
      // Diagnostics only.
    }
    for (const listener of this.listeners) {
      listener(event);
    }
  }
}

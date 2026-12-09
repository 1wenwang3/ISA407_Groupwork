import {
  classifyDanmaku,
  extractDanmakuText,
  findDanmakuContainer,
  findDanmakuNodes,
} from './danmakuExtractor';
import {
  toSerializableDanmaku,
  type CollectedDanmaku,
  type DanmakuCollectedEvent,
} from './danmakuTypes';

const SCAN_DELAY_MS = 100;

export const DANMAKU_EVENT_NAME = 'spoiler-guard:danmaku';
export const DANMAKU_RESET_EVENT_NAME = 'spoiler-guard:danmaku-reset';

// Only structural/text changes matter. Style and class animation changes are
// never observed, so they cannot turn into repeated collection events.
const ROOT_OBSERVER_OPTIONS: MutationObserverInit = {
  childList: true,
  subtree: true,
};
const REGION_OBSERVER_OPTIONS: MutationObserverInit = {
  childList: true,
  characterData: true,
  subtree: true,
};

type DanmakuListener = (event: DanmakuCollectedEvent) => void;
type ResetReason = 'ep_changed' | 'container_replaced';

/**
 * Collects plain HTML DOM danmaku from the bangumi player.
 * It only reads nodes; it never writes to the page DOM.
 */
export class BilibiliDanmakuCollector {
  private started = false;
  private epId: string | null = null;
  private generation = 0;

  private listeners = new Set<DanmakuListener>();
  private rootObserver: MutationObserver | null = null;
  private regionObservers = new Set<MutationObserver>();
  private container: Element | null = null;
  private lastTextByNode = new WeakMap<Element, string>();
  private latestByNode = new Map<Element, CollectedDanmaku>();
  private scanTimer: ReturnType<typeof setTimeout> | null = null;
  private missingLogged = false;
  private foundLogged = false;

  start(): void {
    if (this.started) return;
    this.started = true;
    this.generation += 1;
    this.observeRoot();
    this.scan();
  }

  stop(): void {
    if (!this.started) return;
    this.started = false;
    this.generation += 1;
    this.clearScanTimer();
    this.disconnectRootObserver();
    this.disconnectRegionObservers();
    this.container = null;
    this.lastTextByNode = new WeakMap();
    this.latestByNode.clear();
  }

  reset(epId: string | null): void {
    this.epId = epId;
    this.generation += 1;
    this.clearScanTimer();
    this.disconnectRegionObservers();
    this.container = null;
    this.lastTextByNode = new WeakMap();
    this.latestByNode.clear();
    this.dispatchReset('ep_changed');

    if (this.started) {
      this.observeRoot();
      this.scan();
    }
  }

  subscribe(listener: DanmakuListener): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  getEpId(): string | null {
    return this.epId;
  }

  getDanmaku() {
    return Array.from(this.latestByNode.values()).map(toSerializableDanmaku);
  }

  private onDomChange = (records: MutationRecord[]): void => {
    if (!this.started) return;
    // Defensive filter: attribute-only class/style changes are animation
    // noise even if a future observer configuration starts reporting them.
    if (
      records.length > 0 &&
      records.every(
        (record) =>
          record.type === 'attributes' &&
          (record.attributeName === 'style' || record.attributeName === 'class'),
      )
    ) {
      return;
    }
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

  private observeRoot(): void {
    if (this.rootObserver) return;
    try {
      const observer = new MutationObserver(this.onDomChange);
      observer.observe(document.documentElement, ROOT_OBSERVER_OPTIONS);
      this.rootObserver = observer;
    } catch {
      // No root observation: periodic scans will not happen either.
    }
  }

  private disconnectRootObserver(): void {
    try {
      this.rootObserver?.disconnect();
    } catch {
      // Ignore already-disconnected observers.
    }
    this.rootObserver = null;
  }

  private disconnectRegionObservers(): void {
    for (const observer of this.regionObservers) {
      try {
        observer.disconnect();
      } catch {
        // Ignore already-disconnected observers.
      }
    }
    this.regionObservers.clear();
  }

  private observeRegion(container: Element): void {
    try {
      const observer = new MutationObserver(this.onDomChange);
      observer.observe(container, REGION_OBSERVER_OPTIONS);
      this.regionObservers.add(observer);
    } catch {
      // A container that cannot be observed is simply skipped.
    }
  }

  private scan(): void {
    const generation = this.generation;
    if (!this.started || generation !== this.generation) return;

    const container = findDanmakuContainer();
    if (!container) {
      if (!this.missingLogged) {
        this.missingLogged = true;
        console.info('[spoiler-guard][danmaku] 未找到弹幕容器：播放器可能还没挂载，或结构已变');
      }
      // Player not mounted (yet). Keep the root observer for re-binding.
      if (this.container !== null) {
        this.disconnectRegionObservers();
        this.container = null;
      }
      return;
    }

    const containerChanged = container !== this.container;
    if (containerChanged) {
      this.disconnectRegionObservers();
      this.lastTextByNode = new WeakMap();
      this.latestByNode.clear();
      this.container = container;
      this.observeRegion(container);
      this.dispatchReset('container_replaced');
    } else if (this.regionObservers.size === 0) {
      this.observeRegion(container);
    }

    const nodes = findDanmakuNodes(container);
    if (nodes.length > 0 && !this.foundLogged) {
      this.foundLogged = true;
      this.missingLogged = false;
      console.info(`[spoiler-guard][danmaku] 已定位弹幕容器，本次扫描到 ${nodes.length} 个节点`);
    }
    for (const node of nodes) {
      const text = extractDanmakuText(node);
      if (!text) continue;

      const previousText = this.lastTextByNode.get(node);
      if (previousText === text) continue;
      this.lastTextByNode.set(node, text);

      const danmaku: CollectedDanmaku = {
        type: classifyDanmaku(node),
        text,
        danmakuId: null,
        collectedAt: Date.now(),
        element: node,
      };
      this.latestByNode.set(node, danmaku);

      if (!this.started || generation !== this.generation) return;
      this.emit({ kind: 'added', danmaku, nodeReused: previousText !== undefined });
    }
  }

  private emit(event: DanmakuCollectedEvent): void {
    try {
      document.dispatchEvent(
        new CustomEvent(DANMAKU_EVENT_NAME, {
          detail: {
            kind: event.kind,
            danmaku: toSerializableDanmaku(event.danmaku),
            nodeReused: event.nodeReused,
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

  private dispatchReset(reason: ResetReason): void {
    try {
      document.dispatchEvent(
        new CustomEvent(DANMAKU_RESET_EVENT_NAME, {
          detail: { epId: this.epId, reason },
        }),
      );
    } catch {
      // Diagnostics only.
    }
  }
}

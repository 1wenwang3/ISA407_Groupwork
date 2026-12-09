export type DanmakuType = 'roll' | 'center' | 'unknown';

/**
 * Internal representation. `element` stays inside the content script and is
 * removed by toSerializableDanmaku() before any event leaves the collector.
 */
export interface CollectedDanmaku {
  type: DanmakuType;
  text: string;
  /** No reliable real danmaku ID was verified; never synthesise one. */
  danmakuId: string | null;
  collectedAt: number;
  element: Element;
}

export interface SerializableDanmaku {
  type: DanmakuType;
  text: string;
  danmakuId: string | null;
  collectedAt: number;
}

export interface DanmakuCollectedEvent {
  /** A reused node with new text is still a newly observed danmaku. */
  kind: 'added';
  danmaku: CollectedDanmaku;
  /** True when the text change happened on an already-seen DOM node. */
  nodeReused: boolean;
}

export function toSerializableDanmaku(danmaku: CollectedDanmaku): SerializableDanmaku {
  return {
    type: danmaku.type,
    text: danmaku.text,
    danmakuId: danmaku.danmakuId,
    collectedAt: danmaku.collectedAt,
  };
}

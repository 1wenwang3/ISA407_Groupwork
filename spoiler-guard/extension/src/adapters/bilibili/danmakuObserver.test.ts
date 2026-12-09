import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { BilibiliDanmakuCollector } from './danmakuObserver';
import type { DanmakuCollectedEvent } from './danmakuTypes';
import {
  attachDanmaku,
  createDanmakuPage,
  makeDanmakuNode,
  type DanmakuPageFixture,
} from './danmakuTestDom';
import { FakeCustomEvent, FakeMutationObserver } from './commentTestDom';

describe('BilibiliDanmakuCollector', () => {
  let page: DanmakuPageFixture;
  let collector: BilibiliDanmakuCollector;
  let events: DanmakuCollectedEvent[];

  beforeEach(() => {
    vi.useFakeTimers();
    FakeMutationObserver.reset();
    page = createDanmakuPage();
    collector = new BilibiliDanmakuCollector();
    events = [];
    collector.subscribe((event) => events.push(event));

    vi.stubGlobal('document', page.doc);
    vi.stubGlobal('MutationObserver', FakeMutationObserver);
    vi.stubGlobal('CustomEvent', FakeCustomEvent);
  });

  afterEach(() => {
    collector.stop();
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  async function flushMutations() {
    FakeMutationObserver.triggerAll();
    await vi.advanceTimersByTimeAsync(200);
  }

  it('采集滚动弹幕和居中弹幕文本与类型', () => {
    attachDanmaku(page, makeDanmakuNode('滚动弹幕内容', 'roll'));
    attachDanmaku(page, makeDanmakuNode('居中弹幕内容', 'center'));
    collector.start();

    expect(events).toHaveLength(2);
    expect(events[0].danmaku).toMatchObject({
      type: 'roll',
      text: '滚动弹幕内容',
      danmakuId: null,
    });
    expect(events[1].danmaku.type).toBe('center');
    expect(events[1].danmaku.text).toBe('居中弹幕内容');
    expect(events.every((event) => event.nodeReused === false)).toBe(true);
  });

  it('无法识别 class 时标记为 unknown', () => {
    attachDanmaku(page, makeDanmakuNode('未知类型弹幕', 'unknown'));
    collector.start();

    expect(events[0].danmaku.type).toBe('unknown');
  });

  it('空文本节点被忽略', () => {
    attachDanmaku(page, makeDanmakuNode('   '));
    collector.start();

    expect(events).toHaveLength(0);
    expect(collector.getDanmaku()).toEqual([]);
  });

  it('新弹幕追加后可被采集', async () => {
    attachDanmaku(page, makeDanmakuNode('第一条'));
    collector.start();
    expect(events).toHaveLength(1);

    attachDanmaku(page, makeDanmakuNode('第二条'));
    await flushMutations();

    expect(events).toHaveLength(2);
    expect(events[1].danmaku.text).toBe('第二条');
    expect(events[1].kind).toBe('added');
  });

  it('同一节点文本更新被视为新弹幕并标记节点复用', async () => {
    const node = makeDanmakuNode('旧弹幕');
    attachDanmaku(page, node);
    collector.start();
    expect(events).toHaveLength(1);

    node.textContent = '新弹幕';
    await flushMutations();

    expect(events).toHaveLength(2);
    expect(events[1].danmaku.text).toBe('新弹幕');
    expect(events[1].nodeReused).toBe(true);
  });

  it('仅 style / class 动画变化不产生重复事件', async () => {
    const node = makeDanmakuNode('同一条弹幕');
    attachDanmaku(page, node);
    collector.start();
    expect(events).toHaveLength(1);

    node.setAttribute('style', '--translateX: -100px');
    FakeMutationObserver.triggerAll();
    await vi.advanceTimersByTimeAsync(200);

    expect(events).toHaveLength(1);

    // Even if a scan happens for another reason, unchanged text is ignored.
    FakeMutationObserver.triggerAll();
    await vi.advanceTimersByTimeAsync(200);
    expect(events).toHaveLength(1);
  });

  it('不同节点相同文本仍分别采集', () => {
    attachDanmaku(page, makeDanmakuNode('相同文本'));
    attachDanmaku(page, makeDanmakuNode('相同文本', 'center'));
    collector.start();

    expect(events).toHaveLength(2);
    expect(events.map((event) => event.danmaku.text)).toEqual(['相同文本', '相同文本']);
  });

  it('弹幕容器替换后重新绑定并采集新容器弹幕', async () => {
    attachDanmaku(page, makeDanmakuNode('旧容器弹幕'));
    collector.start();
    expect(events).toHaveLength(1);
    const oldObservers = [...FakeMutationObserver.instances];

    const replacement = createDanmakuPage();
    page.videoArea.removeChild(page.container);
    page.videoArea.appendChild(replacement.container);
    attachDanmaku(replacement, makeDanmakuNode('新容器弹幕'));
    await flushMutations();

    // The document-root observer stays alive to detect future rebuilds;
    // only the old container's region observers are released.
    expect(oldObservers[0].isDisconnected()).toBe(false);
    expect(oldObservers.slice(1).every((observer) => observer.isDisconnected())).toBe(true);
    expect(events.some((event) => event.danmaku.text === '新容器弹幕')).toBe(true);
  });

  it('播放器不存在时不报错且无采集结果', () => {
    page.videoArea.removeChild(page.container);
    expect(() => collector.start()).not.toThrow();
    expect(events).toHaveLength(0);
    expect(collector.getDanmaku()).toEqual([]);
  });

  it('切集后旧状态清理并重新采集当前节点', () => {
    attachDanmaku(page, makeDanmakuNode('切集前弹幕'));
    collector.start();
    const oldObservers = [...FakeMutationObserver.instances];
    expect(oldObservers.length).toBeGreaterThan(0);

    collector.reset('204578');

    expect(oldObservers[0].isDisconnected()).toBe(false);
    expect(oldObservers.slice(1).every((observer) => observer.isDisconnected())).toBe(true);
    expect(collector.getEpId()).toBe('204578');
    expect(events.filter((event) => event.danmaku.text === '切集前弹幕')).toHaveLength(2);

    const newObservers = FakeMutationObserver.instances.slice(oldObservers.length);
    expect(newObservers.length).toBeGreaterThan(0);
    expect(newObservers.every((observer) => !observer.isDisconnected())).toBe(true);
  });

  it('stop 后不再触发回调', async () => {
    attachDanmaku(page, makeDanmakuNode('停止前弹幕'));
    collector.start();
    expect(events).toHaveLength(1);

    collector.stop();
    attachDanmaku(page, makeDanmakuNode('停止后弹幕'));
    await flushMutations();

    expect(events).toHaveLength(1);
    expect(FakeMutationObserver.instances.every((observer) => observer.isDisconnected())).toBe(true);
  });
});

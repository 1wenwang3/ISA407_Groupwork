import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { BilibiliCommentCollector } from './commentObserver';
import type { CommentCollectedEvent } from './commentTypes';
import {
  attachMain,
  attachReplies,
  createCommentPage,
  FakeCustomEvent,
  FakeDocument,
  FakeElement,
  FakeMutationObserver,
  makeMainRenderer,
  makeReplyRenderer,
  type CommentPageFixture,
} from './commentTestDom';

describe('BilibiliCommentCollector', () => {
  let page: CommentPageFixture;
  let collector: BilibiliCommentCollector;
  let events: CommentCollectedEvent[];

  beforeEach(() => {
    vi.useFakeTimers();
    FakeMutationObserver.reset();
    page = createCommentPage();
    collector = new BilibiliCommentCollector();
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

  function startWithMain(text = '这段评论包含剧透') {
    const main = makeMainRenderer({ text });
    attachMain(page, main);
    collector.start();
    return main;
  }

  async function flushMutations() {
    FakeMutationObserver.triggerAll();
    await vi.advanceTimersByTimeAsync(200);
  }

  it('采集正常主评论正文', () => {
    startWithMain('凶手是姐姐');

    expect(events).toHaveLength(1);
    expect(events[0].kind).toBe('added');
    expect(events[0].comment.type).toBe('main');
    expect(events[0].comment.text).toBe('凶手是姐姐');
    expect(events[0].comment.contentStatus).toBe('text');
  });

  it('采集正常主评论昵称', () => {
    attachMain(page, makeMainRenderer({ author: '真实用户昵称' }));
    collector.start();

    expect(events[0].comment.author).toBe('真实用户昵称');
  });

  it('采集回复评论正文', () => {
    const main = makeMainRenderer();
    attachMain(page, main);
    attachReplies(main, [makeReplyRenderer({ text: '回复里的剧透' }).renderer]);
    collector.start();

    const replyEvent = events.find((event) => event.comment.type === 'reply');
    expect(replyEvent).toBeDefined();
    expect(replyEvent?.comment.text).toBe('回复里的剧透');
    expect(replyEvent?.comment.contentStatus).toBe('text');
  });

  it('回复昵称缺失时安全返回 null', () => {
    const main = makeMainRenderer();
    attachMain(page, main);
    attachReplies(main, [makeReplyRenderer({ withUserInfo: false }).renderer]);
    collector.start();

    const replyEvent = events.find((event) => event.comment.type === 'reply');
    expect(replyEvent?.comment.author).toBeNull();
  });

  it('Shadow DOM 某一层缺失时不崩溃且不产出伪造结果', () => {
    page.host.shadowRoot = null;
    expect(() => collector.start()).not.toThrow();
    expect(events).toHaveLength(0);
    expect(collector.getComments()).toEqual([]);
  });

  it('正文包含图片时标记为 rich_unsupported', () => {
    const main = makeMainRenderer({ text: '文字加图片' });
    main.contents.appendChild(new FakeElement('img'));
    attachMain(page, main);
    collector.start();

    expect(events[0].comment.contentStatus).toBe('rich_unsupported');
    expect(events[0].comment.text).toBe('文字加图片');
  });

  it('空正文与提取失败使用不同状态', () => {
    attachMain(page, makeMainRenderer({ text: '' }));
    attachMain(page, makeMainRenderer({ text: '', withRichText: false }));
    collector.start();

    const statuses = events.map((event) => event.comment.contentStatus);
    expect(statuses).toContain('empty');
    expect(statuses).toContain('extract_failed');
  });

  it('新主评论追加后可被采集', async () => {
    startWithMain('第一条');
    expect(events).toHaveLength(1);

    attachMain(page, makeMainRenderer({ text: '第二条' }));
    await flushMutations();

    expect(events).toHaveLength(2);
    expect(events[1].kind).toBe('added');
    expect(events[1].comment.text).toBe('第二条');
  });

  it('回复展开后可采集新回复', async () => {
    const main = startWithMain();
    expect(events).toHaveLength(1);

    attachReplies(main, [makeReplyRenderer({ text: '展开后出现的回复' }).renderer]);
    await flushMutations();

    const replyEvent = events.find((event) => event.comment.type === 'reply');
    expect(replyEvent?.comment.text).toBe('展开后出现的回复');
  });

  it('同一节点正文更新后重新采集为 updated', async () => {
    const main = startWithMain('旧正文');
    expect(events).toHaveLength(1);

    main.contents.textContent = '新正文';
    await flushMutations();

    expect(events).toHaveLength(2);
    expect(events[1].kind).toBe('updated');
    expect(events[1].comment.text).toBe('新正文');
  });

  it('重复 DOM 变化不会无限重复通知', async () => {
    startWithMain();
    expect(events).toHaveLength(1);

    await flushMutations();
    await flushMutations();

    expect(events).toHaveLength(1);
  });

  it('stop 后不再产生新的采集回调', async () => {
    startWithMain();
    expect(events).toHaveLength(1);

    collector.stop();
    attachMain(page, makeMainRenderer({ text: '停止后的评论' }));
    await flushMutations();

    expect(events).toHaveLength(1);
  });

  it('切换 ep_id 后旧观察器断开且临时状态清空', () => {
    startWithMain();
    const oldObservers = [...FakeMutationObserver.instances];
    expect(oldObservers.length).toBeGreaterThan(0);

    collector.reset('204578');

    expect(oldObservers.every((observer) => observer.isDisconnected())).toBe(true);
    expect(collector.getEpId()).toBe('204578');

    const newObservers = FakeMutationObserver.instances.slice(oldObservers.length);
    expect(newObservers.length).toBeGreaterThan(0);
    expect(newObservers.every((observer) => !observer.isDisconnected())).toBe(true);
  });
});

describe('FakeDocument type guard', () => {
  it('is only used as a test stub', () => {
    expect(new FakeDocument().documentElement.tagName).toBe('HTML');
  });
});

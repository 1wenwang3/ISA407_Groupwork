/**
 * Minimal DOM/MutationObserver stubs for Vitest's node environment.
 * These are test fixtures only; they are not used by the extension at runtime.
 */

export class FakeTextNode {
  readonly nodeType = 3;
  constructor(public textContent: string) {}
}

export type FakeChild = FakeElement | FakeTextNode;

function matchesSimple(element: FakeElement, token: string): boolean {
  if (token === '*') return true;

  const remaining = token;
  const hash = remaining.indexOf('#');
  const dot = remaining.indexOf('.');

  let tag = '';
  let id: string | null = null;
  const classes: string[] = [];

  if (hash !== -1 && (dot === -1 || hash < dot)) {
    tag = remaining.slice(0, hash);
    const rest = remaining.slice(hash + 1);
    const nextDot = rest.indexOf('.');
    id = nextDot === -1 ? rest : rest.slice(0, nextDot);
    if (nextDot !== -1) classes.push(...rest.slice(nextDot + 1).split('.').filter(Boolean));
  } else if (dot !== -1) {
    tag = remaining.slice(0, dot);
    classes.push(...remaining.slice(dot + 1).split('.').filter(Boolean));
  } else {
    tag = remaining;
  }

  if (tag && element.tagName !== tag.toUpperCase()) return false;
  if (id && element.id !== id) return false;
  const elementClasses = new Set((element.getAttribute('class') ?? '').split(/\s+/).filter(Boolean));
  return classes.every((name) => elementClasses.has(name));
}

export class FakeElement {
  readonly nodeType = 1;
  readonly tagName: string;
  readonly attributes = new Map<string, string>();
  readonly childNodes: FakeChild[] = [];
  shadowRoot: FakeElement | null = null;
  parentElement: FakeElement | null = null;

  constructor(tagName: string, id?: string) {
    this.tagName = tagName.toUpperCase();
    if (id) this.attributes.set('id', id);
  }

  get id(): string {
    return this.attributes.get('id') ?? '';
  }

  get textContent(): string {
    return this.childNodes.map((child) => child.textContent).join('');
  }

  set textContent(value: string) {
    this.childNodes.length = 0;
    if (value.length > 0) this.childNodes.push(new FakeTextNode(value));
  }

  getAttribute(name: string): string | null {
    return this.attributes.get(name) ?? null;
  }

  setAttribute(name: string, value: string): void {
    this.attributes.set(name, value);
  }

  appendChild(child: FakeChild): FakeChild {
    this.childNodes.push(child);
    if (child instanceof FakeElement) child.parentElement = this;
    return child;
  }

  removeChild(child: FakeChild): void {
    const index = this.childNodes.indexOf(child);
    if (index >= 0) this.childNodes.splice(index, 1);
    if (child instanceof FakeElement) child.parentElement = null;
  }

  querySelector(selector: string): FakeElement | null {
    return this.querySelectorAll(selector)[0] ?? null;
  }

  querySelectorAll(selector: string): FakeElement[] {
    const tokens = selector.trim().split(/\s+/).filter(Boolean);
    let current: FakeElement[] = [this];
    for (const token of tokens) {
      const next: FakeElement[] = [];
      for (const ancestor of current) {
        this.collectMatchingDescendants(ancestor, token, next);
      }
      current = next;
    }
    const unique: FakeElement[] = [];
    for (const element of current) {
      if (!unique.includes(element)) unique.push(element);
    }
    return unique;
  }

  private collectMatchingDescendants(root: FakeElement, token: string, out: FakeElement[]): void {
    for (const child of root.childNodes) {
      if (child instanceof FakeElement) {
        if (matchesSimple(child, token)) out.push(child);
        this.collectMatchingDescendants(child, token, out);
      }
    }
  }
}

export class FakeDocument {
  readonly documentElement = new FakeElement('html');

  querySelector(selector: string): FakeElement | null {
    return this.documentElement.querySelector(selector);
  }

  querySelectorAll(selector: string): FakeElement[] {
    return this.documentElement.querySelectorAll(selector);
  }

  dispatchEvent(): boolean {
    return true;
  }
}

export class FakeMutationObserver {
  static instances: FakeMutationObserver[] = [];

  private readonly callback: MutationCallback;
  private disconnected = false;

  constructor(callback: MutationCallback) {
    this.callback = callback;
    FakeMutationObserver.instances.push(this);
  }

  observe(target: Node, options?: MutationObserverInit): void {
    void target;
    void options;
  }

  disconnect(): void {
    this.disconnected = true;
  }

  isDisconnected(): boolean {
    return this.disconnected;
  }

  trigger(records: MutationRecord[] = []): void {
    if (this.disconnected) return;
    this.callback(records, this as unknown as MutationObserver);
  }

  static triggerAll(): void {
    for (const observer of [...FakeMutationObserver.instances]) {
      observer.trigger();
    }
  }

  static reset(): void {
    FakeMutationObserver.instances = [];
  }
}

export class FakeCustomEvent {
  constructor(
    public type: string,
    public options?: CustomEventInit,
  ) {}
}

export interface CommentPageFixture {
  doc: FakeDocument;
  host: FakeElement;
  feed: FakeElement;
}

export interface MainFixture {
  thread: FakeElement;
  renderer: FakeElement;
  contents: FakeElement;
}

function createShadow(element: FakeElement): FakeElement {
  const shadow = new FakeElement('shadow-root');
  element.shadowRoot = shadow;
  return shadow;
}

function makeUserInfo(author: string): FakeElement {
  const userInfo = new FakeElement('bili-comment-user-info');
  const shadow = createShadow(userInfo);
  const info = new FakeElement('div', 'info');
  shadow.appendChild(info);
  const userName = new FakeElement('div', 'user-name');
  info.appendChild(userName);
  const anchor = new FakeElement('a');
  anchor.textContent = author;
  userName.appendChild(anchor);
  return userInfo;
}

function makeRichText(text: string): { rich: FakeElement; contents: FakeElement } {
  const rich = new FakeElement('bili-rich-text');
  const shadow = createShadow(rich);
  const contents = new FakeElement('p', 'contents');
  contents.textContent = text;
  shadow.appendChild(contents);
  return { rich, contents };
}

export function createCommentPage(): CommentPageFixture {
  const doc = new FakeDocument();
  const module = new FakeElement('div', 'comment-module');
  const body = new FakeElement('div', 'comment-body');
  const host = new FakeElement('bili-comments');
  host.setAttribute('data-params', '1,21818385');
  doc.documentElement.appendChild(module);
  module.appendChild(body);
  body.appendChild(host);

  const hostShadow = createShadow(host);
  const contents = new FakeElement('div', 'contents');
  hostShadow.appendChild(contents);
  const feed = new FakeElement('div', 'feed');
  contents.appendChild(feed);

  return { doc, host, feed };
}

export function makeMainRenderer(
  options: { author?: string; text?: string; withUserInfo?: boolean; withRichText?: boolean } = {},
): MainFixture {
  const thread = new FakeElement('bili-comment-thread-renderer');
  const renderer = new FakeElement('bili-comment-renderer');
  thread.appendChild(renderer);

  const shadow = createShadow(renderer);
  if (options.withUserInfo !== false) {
    shadow.appendChild(makeUserInfo(options.author ?? '主评论用户'));
  }

  let contents = new FakeElement('p', 'contents');
  if (options.withRichText !== false) {
    const rich = makeRichText(options.text ?? '这段评论包含剧透');
    const content = new FakeElement('div', 'content');
    shadow.appendChild(content);
    content.appendChild(rich.rich);
    contents = rich.contents;
  }

  return { thread, renderer, contents };
}

export function makeReplyRenderer(
  options: { author?: string; text?: string; withUserInfo?: boolean } = {},
): { renderer: FakeElement; contents: FakeElement } {
  const renderer = new FakeElement('bili-comment-reply-renderer');
  const shadow = createShadow(renderer);
  if (options.withUserInfo !== false) {
    shadow.appendChild(makeUserInfo(options.author ?? '回复用户'));
  }
  const rich = makeRichText(options.text ?? '回复中包含剧透');
  const main = new FakeElement('div', 'main');
  shadow.appendChild(main);
  main.appendChild(rich.rich);
  return { renderer, contents: rich.contents };
}

export function attachMain(page: CommentPageFixture, main: MainFixture): void {
  page.feed.appendChild(main.thread);
}

export function attachReplies(main: MainFixture, replies: FakeElement[]): void {
  const repliesContainer = new FakeElement('div', 'replies');
  main.renderer.appendChild(repliesContainer);
  const replyContainer = new FakeElement('div', 'reply-container');
  repliesContainer.appendChild(replyContainer);
  const repliesRenderer = new FakeElement('bili-comment-replies-renderer');
  replyContainer.appendChild(repliesRenderer);
  const shadow = createShadow(repliesRenderer);
  const expander = new FakeElement('div', 'expander');
  shadow.appendChild(expander);
  const expanderContents = new FakeElement('div', 'expander-contents');
  expander.appendChild(expanderContents);
  for (const reply of replies) {
    expanderContents.appendChild(reply);
  }
}

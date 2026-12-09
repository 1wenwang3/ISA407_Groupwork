import { FakeDocument, FakeElement } from './commentTestDom';

/** Test-only fixtures built on the shared fake DOM from commentTestDom.ts. */

export interface DanmakuPageFixture {
  doc: FakeDocument;
  videoArea: FakeElement;
  container: FakeElement;
  row: FakeElement;
}

export function createDanmakuPage(): DanmakuPageFixture {
  const doc = new FakeDocument();
  const videoArea = new FakeElement('div');
  videoArea.setAttribute('class', 'bpx-player-video-area');
  doc.documentElement.appendChild(videoArea);

  const container = new FakeElement('div');
  container.setAttribute('class', 'bpx-player-render-dm-wrap');
  videoArea.appendChild(container);

  const maskWrap = new FakeElement('div');
  maskWrap.setAttribute('class', 'bpx-player-dm-mask-wrap');
  container.appendChild(maskWrap);

  const row = new FakeElement('div');
  row.setAttribute('class', 'bpx-player-row-dm-wrap');
  maskWrap.appendChild(row);

  return { doc, videoArea, container, row };
}

export type TestDanmakuType = 'roll' | 'center' | 'unknown';

export function makeDanmakuNode(
  text: string,
  type: TestDanmakuType = 'roll',
): FakeElement {
  const node = new FakeElement('div');
  const classes = ['bili-danmaku-x-dm'];
  if (type === 'roll') classes.push('bili-danmaku-x-roll');
  if (type === 'center') classes.push('bili-danmaku-x-center');
  node.setAttribute('class', classes.join(' '));
  node.setAttribute('style', '--top: 10px; --duration: 8s');
  node.textContent = text;
  return node;
}

export function attachDanmaku(page: DanmakuPageFixture, node: FakeElement): void {
  page.row.appendChild(node);
}

import { describe, expect, it } from 'vitest';
import { parseBangumiEpIdFromUrl } from './urlContext';

describe('parseBangumiEpIdFromUrl', () => {
  it('parses the current bangumi test case', () => {
    expect(parseBangumiEpIdFromUrl('https://www.bilibili.com/bangumi/play/ep204577')).toBe('204577');
  });

  it('parses trailing slash', () => {
    expect(parseBangumiEpIdFromUrl('https://www.bilibili.com/bangumi/play/ep204577/')).toBe('204577');
  });

  it('does not treat ordinary BV video as bangumi ep page', () => {
    expect(parseBangumiEpIdFromUrl('https://www.bilibili.com/video/BV1xx411c7mD/')).toBeNull();
  });

  it('returns null for invalid URLs', () => {
    expect(parseBangumiEpIdFromUrl('not a url')).toBeNull();
  });
});

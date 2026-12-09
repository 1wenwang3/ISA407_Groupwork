import { describe, expect, it } from 'vitest';
import { parseEpisodeMap } from '../shared/settings';
import { resolveEpisodeNo } from '../adapters/bilibili/episodeNumber';

describe('parseEpisodeMap', () => {
  it('parses comma separated pairs', () => {
    expect(parseEpisodeMap('227801=1, 227802=2')).toEqual({ '227801': 1, '227802': 2 });
  });

  it('parses newline separated pairs', () => {
    expect(parseEpisodeMap('227801=1\n227802=2')).toEqual({ '227801': 1, '227802': 2 });
  });

  it('parses json object', () => {
    expect(parseEpisodeMap('{"227801":1}')).toEqual({ '227801': 1 });
  });

  it('drops invalid entries instead of throwing', () => {
    expect(parseEpisodeMap('227801=0, 227802=abc, =3, 227803=3')).toEqual({ '227803': 3 });
  });

  it('returns empty object for blank or broken json', () => {
    expect(parseEpisodeMap('   ')).toEqual({});
    expect(parseEpisodeMap('{oops')).toEqual({});
  });
});

describe('resolveEpisodeNo', () => {
  it('maps known ep id', () => {
    expect(resolveEpisodeNo('227801', { '227801': 1 })).toBe(1);
  });

  it('returns null for unknown or missing ep id', () => {
    expect(resolveEpisodeNo('999', { '227801': 1 })).toBeNull();
    expect(resolveEpisodeNo(null, { '227801': 1 })).toBeNull();
  });
});
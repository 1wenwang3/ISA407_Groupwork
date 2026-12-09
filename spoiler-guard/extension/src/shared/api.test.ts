import { describe, expect, it } from 'vitest';
import { DEFAULT_BACKEND_URL } from './api';

describe('api constants', () => {
  it('defaults to local backend', () => {
    expect(DEFAULT_BACKEND_URL).toBe('http://127.0.0.1:8000');
  });
});

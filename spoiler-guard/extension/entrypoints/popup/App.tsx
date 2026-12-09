import { useEffect, useState } from 'react';
import { getHealth } from '../../src/core/backendClient';

export default function App() {
  const [status, setStatus] = useState<string>('checking...');

  useEffect(() => {
    getHealth()
      .then((h) => setStatus(h.status === 'ok' ? `Backend: ${h.status}` : 'Backend: unexpected'))
      .catch(() => setStatus('Backend: unreachable'));
  }, []);

  return (
    <main className="min-w-72 p-4 font-sans">
      <h1 className="text-lg font-semibold">Spoiler Guard</h1>
      <p className="mt-2 text-sm text-slate-600">Phase 0 skeleton</p>
      <p className="mt-3 rounded bg-slate-100 px-2 py-1 text-xs">{status}</p>
      <p className="mt-3 text-xs text-slate-500">Core NLP/LLM detection runs in local backend.</p>
    </main>
  );
}

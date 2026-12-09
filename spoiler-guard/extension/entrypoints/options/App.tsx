import { useEffect, useState } from 'react';
import { DEFAULT_BACKEND_URL, getBackendUrl, getEpisodeMap, getLocalToken, setBackendUrl, setEpisodeMap, setLocalToken } from '../../src/shared/settings';

export default function App() {
  const [backendUrl, setBackendUrlState] = useState(DEFAULT_BACKEND_URL);
  const [localToken, setLocalTokenState] = useState('');
  const [episodeMapText, setEpisodeMapText] = useState('');
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    void (async () => {
      setBackendUrlState(await getBackendUrl());
      setLocalTokenState((await getLocalToken()) ?? '');
      const map = await getEpisodeMap();
      setEpisodeMapText(
        Object.entries(map)
          .map(([epId, no]) => `${epId}=${no}`)
          .join(', '),
      );
    })();
  }, []);

  const onSave = async () => {
    await setBackendUrl(backendUrl);
    await setLocalToken(localToken);
    await setEpisodeMap(episodeMapText);
    setSaved(true);
    setTimeout(() => setSaved(false), 1500);
  };

  return (
    <main className="mx-auto max-w-2xl p-6 font-sans">
      <h1 className="text-2xl font-semibold">Spoiler Guard Settings</h1>
      <p className="mt-2 text-sm text-slate-600">
        Local backend settings only. Token is stored in extension storage and sent as <code>X-Local-Token</code>.
      </p>

      <div className="mt-4 space-y-4 rounded border border-slate-200 p-4 text-sm">
        <label className="block">
          <span className="font-medium">Backend URL</span>
          <input
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1"
            value={backendUrl}
            onChange={(e) => setBackendUrlState(e.target.value)}
            placeholder={DEFAULT_BACKEND_URL}
          />
        </label>

        <label className="block">
          <span className="font-medium">Local Service Token</span>
          <input
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1"
            value={localToken}
            onChange={(e) => setLocalTokenState(e.target.value)}
            placeholder="Paste backend/data/.local_service_token value"
            type="password"
            autoComplete="off"
          />
        </label>

        <label className="block">
          <span className="font-medium">剧集映射（ep_id=集号）</span>
          <p className="mt-1 text-xs text-slate-500">
            bilibili 的 ep_id 和「第几集」没有可推导关系，必须在这里显式配对，否则后端只能返回
            pending（不遮）。例如：<code>227801=1, 227802=2</code>
          </p>
          <textarea
            className="mt-1 w-full rounded border border-slate-300 px-2 py-1 font-mono text-xs"
            rows={3}
            value={episodeMapText}
            onChange={(e) => setEpisodeMapText(e.target.value)}
            placeholder="227801=1, 227802=2, 227803=3"
          />
        </label>

        <div className="flex items-center gap-3">
          <button
            type="button"
            className="rounded bg-slate-900 px-3 py-1.5 text-white"
            onClick={() => void onSave()}
          >
            Save
          </button>
          {saved ? <span className="text-green-700">Saved</span> : null}
        </div>

        <p className="text-slate-500">
          API keys and core NLP/LLM logic remain backend-only. Do not put API keys in extension settings.
        </p>
      </div>
    </main>
  );
}

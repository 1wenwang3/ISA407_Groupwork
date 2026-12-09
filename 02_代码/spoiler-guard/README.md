# Spoiler Guard

Spoiler detection and masking for danmaku (bullet comments) and web reviews, conditioned on **how far the viewer has watched**.

> **Status: complete and demonstrated end to end.** Backend 184 tests passing, extension 81 tests passing, extension built and verified on a live Bilibili episode page. The earlier "Phase 0 skeleton" note is obsolete and has been removed.

## The idea in one paragraph

Two real danmaku from episode 9 make the problem concrete. `高濑！！！出现了` ("Takase showed up!") was posted at 32:33 and is a spoiler, because the reveal that he is the killer does not land until 39:21. `该说不说，这高濑英语还怪好的` ("say what you like, his English is decent") was posted at 40:12, after the reveal, and is ordinary chatter. Same character, same episode, seven minutes apart. A text classifier sees one feature — the name — and can only return one answer. This system adds a second signal: a curated event knowledge base that records, for every plot stage, the episode and second at which it is revealed. A danmaku is masked when the stage it refers to is revealed later than the viewer's current position.

Both of those example danmaku are, in fact, misjudged by the current system: the first is missed, the second is masked for the whole episode. That failure mode is described under *Known limitations* rather than hidden.

## Pipeline

```
Bilibili watch page
  └─ content script collects danmaku text + current video second + episode number
       └─ POST /api/v1/detect/batch   (X-Local-Token)
            └─ progress_detector: match danmaku → one of 161 stages
                 └─ compare (stage.episode, stage.unlock_sec) with (episode, position)
                      └─ spoiler_time_ms  →  extension blurs the danmaku until that moment
```

Three verdicts are possible:

| Verdict | Returned value | Meaning |
| --- | --- | --- |
| revealed later in the same episode | `unlock_sec * 1000` | mask until that timestamp |
| revealed in a later episode | `NEVER_UNMASK_MS` (10,000,000,000) | mask for the whole video |
| already revealed | `is_spoiler = false` | do not mask |

## Results

Test set: episodes 9–10, 14,199 danmaku, 502 spoilers (3.54%). Random PR-AUC = 0.0354.

| Method | PR-AUC | ROC-AUC |
| --- | --- | --- |
| Supervised text classifier (char 1–4-gram TF-IDF + LR) | 0.1867 | 0.8374 |
| Zero-shot progress-aware matching (no training) | **0.2412** | 0.7226 |
| Keyword rule baseline | 0.0004 (F1) | — |

Mechanism check: 161 stages × 2 progress points = 322 decision points. The progress rule is correct on 100% of them; a progress-blind classifier on 50%.

Masking behaviour on the test set at the default similarity floor of 0.15: 1,693 danmaku masked, of which 185 are true spoilers (precision 10.9%, recall 36.9%). Raising the floor to 0.30 lifts precision to 41.6% at 25.1% recall. See *Known limitations*.

## Architecture boundaries

- **Browser extension (`extension/`)** — WXT + Manifest V3 + React + TypeScript. Collects Bilibili data, tracks video context, talks to the backend, applies the mask. **Does not perform NLP inference and does not store API keys.**
- **Local backend (`backend/`)** — Python + FastAPI + SQLite. Text preprocessing, retrieval, progress matching, timing, masking decisions, annotation workbench, dataset export.
- **External AI (optional)** — OpenAI-compatible endpoint; keys live only in backend environment variables. Not configured in this submission, therefore systems 1 and 2 have no real outputs.

Standing constraints kept from the design phase:

- Danmaku acquisition and screen masking are separate concerns; masking is done on DOM nodes.
- Plot timestamps may only come from curated event records or subtitle-derived evidence. When a time cannot be established, `spoiler_time_ms` is null and nothing is masked.
- Video context is keyed by `platform/bvid/cid/p`; switching episodes clears transient state and reloads the timeline.
- FastAPI listens on `127.0.0.1` only and requires a local service token; CORS is not treated as a security boundary; logs are redacted.

## Repository layout

```
spoiler-guard/
  backend/            FastAPI + SQLite
    app/api/v1/       detection, danmaku, annotation, story endpoints
    app/services/     progress_detector.py, detection_service.py, annotation services
    app/ml/           dataset export, TF-IDF training, inference
    scripts/          baselines and the C-line experiments
    data/ml/          datasets, models, metric logs
  extension/          WXT + Manifest V3
    src/adapters/     Bilibili danmaku extraction, episode-number resolution
    src/core/         coordinator, decision logic, mask style
    entrypoints/      content, background, options
  README.md
```

Material that is not part of the runnable system (event tables, evaluation workbooks, experiment summaries) sits in the group archive; see the repository one level above.

## Quick start

### Backend

```bash
cd backend
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
cp .env.example .env
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
curl http://127.0.0.1:8000/health
```

The local service token is written to `backend/data/.local_service_token` on first start; paste its content into the extension options page.

### Extension

```bash
cd extension
pnpm install          # or: corepack pnpm install
pnpm test             # 81 tests
pnpm build            # output in .output/chrome-mv3
```

Load in Chrome: `chrome://extensions` → enable Developer mode → *Load unpacked* → select `extension/.output/chrome-mv3`.

Then open the options page and fill in three fields: backend URL, local service token, and the episode map (one `ep_id=episode` pair per line; the mapping used for *Unnatural* is in the group archive).

### Data pipeline

```bash
cd backend
python scripts/sklearn_baseline.py --data-dir data/ml/datasets
python scripts/evaluate_split.py   --data-dir data/ml/datasets
python scripts/tune_threshold.py   --data-dir data/ml/datasets
python scripts/实验二_零样本进度感知.py
```

## Team and contribution

| Member | Student ID | Contribution | Area |
| --- | --- | --- | --- |
| 卢奕霖 | 2685764 | **TODO __%** | Progress-aware detection (C), second-level backend integration, browser extension, evaluation (D) |
| TODO | TODO | TODO __% | Data and annotation (A) |
| TODO | TODO | TODO __% | Supervised baselines (B) |
| TODO | TODO | TODO __% | Masking and metrics (D) |

> Percentages must sum to 100%. This table must be filled in before packaging; the assignment requires the contribution breakdown to appear in this file.

## Known limitations

1. **Masking precision is low at the default threshold.** Only 10.9% of masked danmaku are true spoilers. The similarity floor should be raised to 0.30 in any deployment; this is documented rather than silently patched.
2. **Recall ceiling ≈ 39%.** The bottleneck is matching a short danmaku (median 8 characters) to a long stage description, not the progress rule, which is exact. The two danmaku quoted at the top illustrate it: the 12-character spoiler is matched to an episode-8 stage and treated as already revealed, while the post-reveal remark is matched to an episode-10 stage and masked for the whole video. Both are single-name utterances, and the name recurs in every episode.
3. **Whole-danmaku blur rather than span blur.** Chosen for DOM stability, and supported by the finding that in 27 of 30 reviewed cases the clause-level mask covers the entire message anyway.
4. **Word-level models collapse under phonetic variation.** Pinyin conversion drops PR-AUC by 73%, close to chance. Character n-grams are also harmed by inserted separators (−27%) and spaces (−24%), which a client-side normalisation step would remove.
5. **No spoiler sub-type labels.** `spoiler_type` is empty for all spoiler rows, so no per-category breakdown is reported.
6. **Labels were reviewed by consensus, not independently.** No inter-annotator coefficient is reported.
7. **Systems 1 and 2 have no real outputs.** They are presented as a design trade-off, not as an experimental result, because no model service was configured.

## AI assistance

See the [English prompt record](../prompts.md). All AI-generated code was executed and tested; all numbers in this README were regenerated from the scripts in this repository.
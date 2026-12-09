# never learn papers — Progress-Aware Danmaku Spoiler Detection with Local Masking

ISA 407 Natural Language Processing, final project (AIAT, Xi'an Jiaotong-Liverpool University).

The system targets Bilibili first: a browser extension collects live danmaku and the comment section from a playback page, sends them to a local backend together with the current playback position, and the backend matches each text against a stage in the *Unnatural* (非自然死亡) plot event base. It then compares the moment at which that stage becomes public with the point the viewer has reached, and decides whether to mask the text and when to release it.

The whole decision reduces to one comparison:

\[
(\text{episode},\ \text{unlock\_sec}) > (\text{completed\_episode},\ \text{position\_second})
\]

The left side is where the content is revealed (episode, second); the right side is where the viewer stands. A larger left side means mask; equality counts as already revealed.

## Members and contributions

| Name | Chinese | Student ID | Contribution |
| --- | --- | --- | --- |
| Qi Zhang | 张淇 | 2686021 | 25% |
| Wen Wang | 王雯 | 2144649 | 25% |
| Chenshan Zhao | 赵晨杉 | 2685598 | 25% |
| Yilin Lu | 卢奕霖 | 2685764 | 25% |

Equal split, 25% each. What each of us actually did:

- **Qi Zhang** — engineering layer: project structure, EP/CID detection, danmaku and comment collection, FastAPI service and local token authentication, SQLite storage and migrations, annotation workbench, story-review workbench, extension–backend integration, in-page masking styles.
- **Wen Wang** — supervised baselines: keyword rules, TF-IDF with logistic regression, frozen BERT, MacBERT fine-tuning archive and cross-episode duplicate analysis; robustness and normalisation-recovery experiments; writing and number-checking of the static-comparison report.
- **Chenshan Zhao** — event base: plot timeline, the rule for splitting events into stages, second-level verification of all ten episodes, assembly of the v5 workbook; breakdown of the assignment and organisation of submission material.
- **Yilin Lu** — progress-aware detection and evaluation: the second-level rule and three-state masking, `progress_detector.py` in the backend, episode mapping and mask styles in the extension, the three progress-aware experiments (mechanism, zero-shot, fusion), the residual review of masked comments and the threshold sweep, report and reproduction structure.

Module-level ownership is mapped in `01_文档/项目代码架构说明.md`; the AI prompt record is in `prompts.md`.

## Repository layout

```
never_learn_papers/
├── README.md                     this file
├── prompts.md                    AI use record (English, 58 entries)
├── never_learn_papers.pptx       class presentation (10 minutes)
├── 01_文档/                       documents
│   ├── 项目代码架构说明.md          rule, data flow, code map, experiment scripts
│   ├── 静态分类对比与鲁棒性分析报告.md  TF-IDF / frozen BERT / MacBERT, mechanism, robustness
│   ├── 进度感知实验小结.md          conclusions of the three progress-aware experiments
│   ├── bilibili-dom-notes.md       danmaku DOM structure and scraping notes
│   ├── danmaku_import_report.md    import statistics for the ten XML files
│   └── MacBERT跨集重复原文分析.docx  cross-episode duplicate-message leakage check
├── 02_代码/                       code
│   ├── episode_events.csv          53 plot events
│   ├── episode_events_stage.csv    161 stages with trigger and unlock windows
│   ├── nlp_core/                   rule core: stage decision, event table, metrics, classifier baselines
│   ├── spoiler-guard/
│   │   ├── backend/                FastAPI + annotation + story review + ML module
│   │   │                           data/ holds datasets, experiment logs, ten XML files, story source, model artifacts
│   │   └── extension/              WXT browser extension (collect, coordinate, mask)
│   ├── scripts/                    event base build (xlsx → csv)
│   ├── tests/                      unit tests for the stage rule and metrics
│   └── .models/                    BGE-small-zh (ONNX) and the Chinese BERT tokenizer
├── 03_数据/                       data
│   ├── 非自然死亡_事件库_校验整理版v5.xlsx
│   └── README_数据说明.md
└── 04_结果/                       results
    ├── 冻结BERT完整运行/            frozen BERT full-run metrics and predictions
    ├── 鲁棒性测试交付/             seven perturbation families, normalisation recovery (self-contained)
    ├── D08_残留复核/               30-row semantic residual review with human judgement
    ├── D10_鲁棒性测试结果.md        perturbation summary table
    └── 历史模型产物/               two earlier TF-IDF versions, kept as negative results
```

The dataset exists exactly once, at `02_代码/spoiler-guard/backend/data/ml/datasets/`. Every script reads that copy; there are no duplicates.

## Paths that must not move

- **Stage table**: `02_代码/episode_events_stage.csv`. The backend reads it as `../../episode_events_stage.csv`, so the working directory when starting the backend must be `02_代码/spoiler-guard/backend`, and the table must stay a sibling of `spoiler-guard/`.
- **Training data**: `02_代码/spoiler-guard/backend/data/ml/datasets/{train,validation,test}.csv`.
- **Experiment logs**: `02_代码/spoiler-guard/backend/data/ml/logs/`; every reported number is read from here.
- **Encoder**: `02_代码/.models/bge-small-zh-v1.5/`. Scripts resolve it relative to `02_代码` as the project root, so this level cannot be relocated.

## Main results

Text-only baselines, same data and same protocol (threshold chosen on validation):

| Model | Test PR-AUC / ROC-AUC |
| --- | --- |
| TF-IDF + logistic regression (the reported baseline) | 0.1867 / 0.8374 |
| Frozen BERT + LR | 0.0967 / 0.7103 |
| Fine-tuned MacBERT | 0.1272 / 0.7410 |

Progress-aware detection and evaluation:

| What | Result |
| --- | --- |
| 322 decision points, mechanism comparison | with progress 100% vs without progress 50% |
| BGE zero-shot progress-aware detection | test PR-AUC 0.2412, no training, above TF-IDF |
| Fusion of progress and text scores | the weight selected on validation does not transfer across episodes; reported as a negative result |
| Residual review of masked comments | 1,693 masked, 185 true spoilers, 1,508 false masks; precision 10.93%, recall 36.85% |
| Threshold sweep | similarity floor 0.15 → recommended 0.30 |
| Seven perturbation families | pinyin worst at −73.2% PR-AUC; separator-type damage fully recovered after normalisation |

## Reproduction

### 1. Backend

```bash
cd 02_代码/spoiler-guard/backend
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e . && pip install -r ml_requirements.txt
uvicorn app.main:app --port 8000
```

Health check at `GET http://127.0.0.1:8000/health`; annotation workbench at `/annotation`; story review at `/story-review`.
Local endpoints require `X-Local-Token`; the token is generated on first start at `backend/data/.local_service_token`.

### 2. Supervised baseline (TF-IDF + logistic regression)

```bash
cd 02_代码/spoiler-guard/backend
python scripts/sklearn_baseline.py
python scripts/evaluate_split.py
```

test PR-AUC 0.1867 / ROC-AUC 0.8374; F1@0.5 = 0.2409. If the threshold chosen on validation (0.85) is used instead, F1 = 0.1348 — two different operating points; the report uses the former consistently.

### 3. Three progress-aware experiments

```bash
cd 02_代码/spoiler-guard/backend
PYTHONPATH=. python scripts/实验一_机制对比.py
PYTHONPATH=. python scripts/实验二_零样本进度感知.py   # needs 02_代码/.models/bge-small-zh-v1.5
PYTHONPATH=. python scripts/实验三_融合权重.py
```

Output goes to `data/ml/logs/expr{1,2,3}*.json`.

### 4. Robustness

```bash
cd 04_结果/鲁棒性测试交付
python robustness_test.py --data test.csv --model sklearn_tfidf_binary.pkl
python normalization_recovery.py --out normalization_run.local
```

### 5. Unit tests

```bash
cd 02_代码 && python -m pytest tests
```

### 6. Browser extension

```bash
cd 02_代码/spoiler-guard/extension
corepack pnpm install
pnpm dev          # or pnpm build → .output/chrome-mv3
```

Load `.output/chrome-mv3` in Chrome, then enter the backend URL, the token and the ten-episode ep_id → episode-number mapping on the options page.
To check that masking is actually applied, run `document.querySelectorAll('[data-spoiler-guard-mask="true"]').length` in the page console.

## Large files and weights

| File | Location | Note |
| --- | --- | --- |
| `model.onnx` (BGE-small-zh, 23 MB) | `02_代码/.models/bge-small-zh-v1.5/` | in repo; required by the zero-shot experiment |
| `encoder.onnx` (bert-base-chinese, 98 MB) | GitHub Release asset | place in `02_代码/.models/bert-base-chinese/` to reproduce the frozen-BERT experiment |
| `model.safetensors` (MacBERT, 409 MB) | GitHub Release asset | place in `data/ml_models/macbert-run-01/best/` to reproduce MacBERT inference |
| Ten danmaku XML files (7.6 MB) | `02_代码/spoiler-guard/backend/data/danmaku/` | in repo; raw input for the import script |

## Known limitations

1. Stage matching uses a char TF-IDF cosine similarity that was never trained; the 0.15 floor is a hand-set empirical value, the threshold sweep shows 0.30 is more reasonable, and production was not changed back.
2. End-to-end recall is bounded by whether the correct stage can be matched at all; the ceiling is about 39%.
3. The engineering layer blurs the whole danmaku, the algorithm layer masks the spoiling clause; the two granularities differ.
4. The `spoiler_type` field is empty throughout, so results cannot be sliced by spoiler type.
5. The keyword baseline barely covers the test set (F1 ≈ 0.004).
6. The early three-stage design (retrieval, LLM span location, progress masking) never reached production; it was replaced by the single-stage `progress_detector.py`.

## Use of AI

The full prompt record is in `prompts.md` (58 entries, English). It covers code generation, debugging, experiment design and writing, and keeps rejected suggestions alongside accepted ones.
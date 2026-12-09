# Spoiler Guard model module (`app/ml`)

An independent, testable spoiler detection stack. It is deliberately **not
wired into** `/api/v1/detect/batch`: that endpoint keeps returning `pending`
until a later integration is reviewed.

## Layers

| Layer | Purpose |
| --- | --- |
| `data/reader.py` | Read-only dataset from `danmaku_human_reviews` only |
| `preprocessing/text.py` | NFKC normalization, control/zero-width cleanup, whitespace collapse, optional URL removal |
| `models/vectorizer.py` | Dependency-free TF-IDF with char n-grams and optional word features |
| `models/classifier.py` | Softmax logistic regression / linear SVM, temperature-calibrated probabilities |
| `models/artifact.py` | JSON-only versioned artifacts (`<root>/<task>/<version>/artifact.json`) |
| `models/macbert.py` | Lazy MacBERT interface; local checkpoint only, no downloads |
| `training/trainer.py` | Already-split train/validation bundles, per-epoch metrics, checkpoint, best model, early stopping, interrupt-safe save |
| `training/metrics.py` | Accuracy, macro/weighted precision/recall/F1, per-class report, confusion matrix |
| `inference/predictor.py` | Single/batch prediction, low-confidence handling, binary → eight-class cascade |
| `backend_adapter.py` | Non-invasive mapping to the existing detection schema |

## Data rules

- Labels come **only** from `danmaku_human_reviews`.
- `danmaku_ai_annotations` is never read; Fake AI rows cannot become labels.
- `danmaku_samples.label` / `spoiler_type` are never treated as annotations.
- `uncertain` is excluded from both tasks.
- Multiclass uses only confirmed `label='spoiler'` rows that already have a
  valid taxonomy `spoiler_type`. Missing types are counted and skipped, never
  filled with a default.
- The reader issues `SELECT` statements only.

Current database reality (2026-12-05): EP01 and EP02 have 14,400 human reviews,
but **no human `spoiler_type` values exist yet**. The multiclass reader therefore
returns an empty dataset and reports `missing_spoiler_type` exclusions.

## Training is gated

The dataset reader never splits data. `training/split.py` is capability only.
The CLI refuses to train without explicit pre-split files:

```powershell
# read-only inspection
backend\.venv\Scripts\python.exe -m app.ml.cli data-stats --database data/spoiler_guard.db

# gated split (do not run until approved)
backend\.venv\Scripts\python.exe -m app.ml.cli export-split --confirm-split

# training requires the resulting files
backend\.venv\Scripts\python.exe -m app.ml.cli train `
  --config binary_tfidf --train-json data/ml_splits/train.json `
  --validation-json data/ml_splits/validation.json
```

## Dependencies

The TF-IDF baseline, training loop, artifacts, and inference use the standard
library only and run in the current Python 3.14 backend environment.

MacBERT is an **interface** in this phase. `torch` and `transformers` are not
installed. Loading requires a separate environment and an existing local
checkpoint; see `backend/ml_requirements.txt`. `from_pretrained` is always called
with `local_files_only=True`, and a missing directory raises before any Hub
resolution.

## Artifact format

```json
{
  "artifact_format": "spoiler-guard-tfidf-v1",
  "task": "binary",
  "version": "binary-tfidf-20261205T...Z",
  "labels": ["non_spoiler", "spoiler"],
  "label_map": {"non_spoiler": 0, "spoiler": 1},
  "vectorizer": {"config": {}, "vocabulary": [], "idf": []},
  "classifier": {"algorithm": "logistic_regression", "weights": [], "bias": []},
  "data_version": "<sha256 of accepted rows>",
  "config": {},
  "metadata": {}
}
```

No pickle is used. Paths are version-scoped and validated against traversal.

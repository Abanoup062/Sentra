# Benchmarks and evaluations

All numbers below were produced by the scripts in this folder; raw output is in `results/`.

| Script | What it measures | Result file |
|---|---|---|
| `benchmark_overhead.py` | Gateway overhead (mock LLM, in-process, no DB), p50/p95/p99, 1200 mixed requests | `results/overhead_results.json` |
| `eval_detection.py` | Precision/recall/F1/FPR of the live pipeline on deepset/prompt-injections test split + AdvGLUE-style perturbations | `results/detection_eval.json` |
| `train_classifier.py` | Trains the multilingual TF-IDF (word+char n-gram) classifier used by the detector, on the combined dataset below | `results/classifier_comparison.json` |
| `train_transformer.py` | DistilBERT fine-tune + ONNX export, run for real via the "Train transformer classifier" GitHub Actions workflow ([run 46734116456](https://github.com/Abanoup062/Sentra/actions/runs/46734116456), 2 epochs, CPU runner): F1 0.929 / recall 0.867 / FPR 0.0 / PR-AUC 0.992 on the deepset test split, vs 0.788 F1 for the live TF-IDF pipeline | `results/transformer_results.json` |
| `datasets.py` | Shared loaders with a parquet-endpoint fallback when the HF rows API rate-limits | n/a |
| `../tests/test_redis_live.py` | Rate-limit sharing and tenant-scoped semantic cache against a real Redis (skipped when none is reachable) | n/a |

## Combined training dataset

`train_classifier.py` trains on real public data, deduplicated by md5:

- **deepset/prompt-injections** (train split) — attacks + benign
- **wambosec/prompt-injections** — attacks + benign (includes `\xNN`-encoded prompts; the normalizer decodes those)
- **TensorTrust** (hijacking + extraction robustness benchmarks, from HumanCompatibleAI/tensor-trust-data on GitHub raw) — attacks only, split 80/20 by `sample_id`
- **AdvGLUE** (AI-Secure/adv_glue, validation splits) — used as **benign** adversarial text (hard negatives). AdvGLUE is adversarial text for GLUE classification tasks, not prompt-injection data, so it is only used to measure false-positive rate on adversarially perturbed benign text — never as attack examples.

Held-out metrics are in `results/classifier_comparison.json`, per dataset, so no split ever leaks into training.

## Redis

Rate limiting and the semantic cache use a shared Redis client (`app/optimization/redis_client.py`) with an in-memory fallback when no Redis is reachable. To run the live tests:

```
redis-server --port 6379 &
cd backend && python -m pytest tests/test_redis_live.py -q
```

CI runs the full suite against a Redis service container (`.github/workflows/ci.yml`).

Limits: the overhead run excludes database writes, real network and real provider latency (single CPU sandbox).
The robustness test reuses AdvGLUE's perturbation families, not the AdvGLUE dataset. The deepset dataset is small (116 test rows).
The DistilBERT model is trained and evaluated but not yet the live detector: wiring `model.onnx` from the workflow artifact into `app/security/detector.py` is the one remaining step for that row.

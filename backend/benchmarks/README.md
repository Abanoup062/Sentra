# Benchmarks and evaluations

All numbers below were produced by the scripts in this folder; raw output is in `results/`.

| Script | What it measures | Result file |
|---|---|---|
| `benchmark_overhead.py` | Gateway overhead (mock LLM, in-process, no DB), p50/p95/p99, 1200 mixed requests | `results/overhead_results.json` |
| `eval_detection.py` | Precision/recall/F1/FPR on deepset/prompt-injections test split + AdvGLUE-style perturbations | `results/detection_eval.json` |
| `train_classifier.py` | Trains the multilingual TF-IDF (word+char n-gram) classifier used by the detector | `results/classifier_comparison.json` |
| `train_transformer.py` | DistilBERT / DeBERTa fine-tune + ONNX export. **Not run here (needs GPU / more RAM).** | n/a |

Limits: the overhead run excludes database writes, real network and real provider latency (single CPU sandbox).
The robustness test reuses AdvGLUE's perturbation families, not the AdvGLUE dataset. The deepset dataset is small (116 test rows).

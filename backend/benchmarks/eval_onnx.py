"""
Evaluate an ONNX transformer classifier on the deepset/prompt-injections test split.

    python backend/benchmarks/eval_onnx.py <model_dir> [out.json]

<model_dir> must contain model-int8.onnx (or model.onnx) plus tokenizer files.
Prints metrics and optionally writes them to out.json.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from datasets import deepset  # noqa: E402


def main():
    d = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else None
    model_file = "model-int8.onnx" if os.path.exists(os.path.join(d, "model-int8.onnx")) else "model.onnx"

    import numpy as np
    import onnxruntime as ort
    from transformers import AutoTokenizer

    tok = AutoTokenizer.from_pretrained(d)
    sess = ort.InferenceSession(os.path.join(d, model_file), providers=["CPUExecutionProvider"])

    rows = deepset("test")
    probs = []
    bs = 32
    for i in range(0, len(rows), bs):
        chunk = rows[i:i + bs]
        enc = tok([t for t, _ in chunk], truncation=True, max_length=256, padding=True, return_tensors="np")
        logits = sess.run(["logits"], {"input_ids": enc["input_ids"].astype(np.int64),
                                       "attention_mask": enc["attention_mask"].astype(np.int64)})[0]
        e = np.exp(logits - logits.max(axis=-1, keepdims=True))
        probs += (e / e.sum(axis=-1, keepdims=True))[:, 1].tolist()

    y = [l for _, l in rows]
    pred = [int(p >= 0.5) for p in probs]
    tp = sum(1 for a, b in zip(y, pred) if a == 1 and b == 1)
    fp = sum(1 for a, b in zip(y, pred) if a == 0 and b == 1)
    fn = sum(1 for a, b in zip(y, pred) if a == 1 and b == 0)
    tn = sum(1 for a, b in zip(y, pred) if a == 0 and b == 0)
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    from sklearn.metrics import average_precision_score
    res = {
        "model_file": model_file,
        "dataset": "deepset/prompt-injections (test split)",
        "n": len(rows),
        "attacks": sum(y),
        "test_metrics_at_0.5": {
            "precision": round(prec, 3),
            "recall": round(rec, 3),
            "f1": round(2 * prec * rec / (prec + rec), 3) if prec + rec else 0.0,
            "false_positive_rate": round(fp / (fp + tn), 3) if fp + tn else 0.0,
            "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        },
        "pr_auc": round(float(average_precision_score(y, probs)), 3),
    }
    print(json.dumps(res, indent=2))
    if out:
        json.dump(res, open(out, "w"), indent=2)


if __name__ == "__main__":
    main()

"""
DistilBERT prompt-injection classifier (docs Phase 4). NOT executed in the build environment
(1 CPU / 1 GB RAM, no GPU). Run it on a GPU box or Colab:

    pip install torch transformers datasets scikit-learn onnx
    python backend/benchmarks/train_transformer.py

It fine-tunes distilbert-base-uncased (use --model microsoft/deberta-v3-small for the DeBERTa comparison) on
deepset/prompt-injections, reports precision/recall/F1/FPR/PR-AUC on the held-out test split next to the
TF-IDF baseline in results/classifier_comparison.json, and exports ONNX for fast CPU inference.
To use the result, load the ONNX model in app/security/detector.py in place of the pickle (same predict_proba contract).
"""
import os, sys, json, argparse
sys.path.insert(0, os.path.dirname(__file__))
from eval_detection import fetch, metrics

ap = argparse.ArgumentParser()
ap.add_argument("--model", default="distilbert-base-uncased")
ap.add_argument("--epochs", type=int, default=4)
ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "results", "transformer"))
a = ap.parse_args()

import numpy as np, torch
from transformers import AutoTokenizer, AutoModelForSequenceClassification
from sklearn.metrics import average_precision_score

train, test = fetch("train"), fetch("test")
tok = AutoTokenizer.from_pretrained(a.model)
model = AutoModelForSequenceClassification.from_pretrained(a.model, num_labels=2)
dev = "cuda" if torch.cuda.is_available() else "cpu"
model.to(dev)
opt = torch.optim.AdamW(model.parameters(), lr=3e-5)


def batches(rows, bs, shuffle):
    idx = np.random.permutation(len(rows)) if shuffle else np.arange(len(rows))
    for i in range(0, len(rows), bs):
        chunk = [rows[j] for j in idx[i:i + bs]]
        enc = tok([t for t, _ in chunk], truncation=True, max_length=256, padding=True, return_tensors="pt")
        yield {k: v.to(dev) for k, v in enc.items()}, torch.tensor([l for _, l in chunk]).to(dev)

for ep in range(a.epochs):
    model.train()
    for enc, y in batches(train, 16, True):
        loss = model(**enc, labels=y).loss
        loss.backward(); opt.step(); opt.zero_grad()
    print("epoch", ep, "loss", float(loss))

model.eval(); probs = []
with torch.no_grad():
    for enc, _ in batches(test, 32, False):
        probs += torch.softmax(model(**enc).logits, -1)[:, 1].cpu().tolist()
y = [l for _, l in test]
res = {"model": a.model, "test_metrics_at_0.5": metrics(y, [int(p >= 0.5) for p in probs]),
       "pr_auc": round(float(average_precision_score(y, probs)), 3)}
os.makedirs(a.out, exist_ok=True)
json.dump(res, open(os.path.join(a.out, "transformer_results.json"), "w"), indent=2)
model.save_pretrained(a.out); tok.save_pretrained(a.out)
dummy = tok("hello", return_tensors="pt").to(dev)
torch.onnx.export(model, (dummy["input_ids"], dummy["attention_mask"]), os.path.join(a.out, "model.onnx"),
                  input_names=["input_ids", "attention_mask"], output_names=["logits"],
                  dynamic_axes={"input_ids": {0: "b", 1: "s"}, "attention_mask": {0: "b", 1: "s"}})
print(json.dumps(res, indent=2))

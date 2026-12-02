"""
DistilBERT prompt-injection classifier (docs Phase 4). NOT executed in the build environment
(1 CPU / 1 GB RAM, no GPU). Run it on a GPU box, Colab, or the "Train transformer classifier"
GitHub Actions workflow:

    pip install torch transformers scikit-learn onnx onnxscript pyarrow
    python backend/benchmarks/train_transformer.py

Fine-tunes distilbert-base-uncased (use --model microsoft/deberta-v3-small for the DeBERTa
comparison) on the COMBINED dataset (deepset + wambosec + TensorTrust attacks, benign from
deepset + wambosec + AdvGLUE hard negatives; see datasets.combined_split), reports
precision/recall/F1/FPR/PR-AUC per held-out source, and exports ONNX for fast CPU inference.
Then run publish-transformer-model.yml to quantize, evaluate and release the model; the
detector loads it via app/security/weights/transformer/model-int8.onnx (same predict_proba
contract as the pickle), falling back to TF-IDF when the file is absent.
"""
import os, sys, json, argparse
sys.path.insert(0, os.path.dirname(__file__))
from datasets import combined_split
from eval_detection import metrics

ap = argparse.ArgumentParser()
ap.add_argument("--model", default="distilbert-base-uncased")
ap.add_argument("--epochs", type=int, default=2)
ap.add_argument("--batch-size", type=int, default=32)
ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "results", "transformer"))
ap.add_argument("--arabic", action="store_true", help="add the Arabic augmentation sets (ar_hard_*.jsonl) to training")
a = ap.parse_args()

import numpy as np, torch
from transformers import AutoTokenizer, AutoModelForSequenceClassification
from sklearn.metrics import average_precision_score

train, held_out = combined_split()
if a.arabic:
    from datasets import ar_hard_benign, ar_hard_attack
    arb = ar_hard_benign()
    ara = ar_hard_attack()
    train = train + arb + ara
    held_out["ar_hard_benign_test"] = arb[-20:]
    held_out["ar_hard_attack_test"] = ara[-20:]
    print(f"arabic augmentation: +{len(arb)} benign +{len(ara)} attack")
print(f"train rows: {len(train)} ({sum(l for _, l in train)} attacks)")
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
    for enc, y in batches(train, a.batch_size, True):
        loss = model(**enc, labels=y).loss
        loss.backward(); opt.step(); opt.zero_grad()
    print("epoch", ep, "loss", float(loss), flush=True)


def eval_rows(rows):
    model.eval(); probs = []
    with torch.no_grad():
        for enc, _ in batches(rows, 64, False):
            probs += torch.softmax(model(**enc).logits, -1)[:, 1].cpu().tolist()
    y = [l for _, l in rows]
    m = metrics(y, [int(p >= 0.5) for p in probs])
    if 0 < sum(y) < len(y):
        m["pr_auc"] = round(float(average_precision_score(y, probs)), 3)
    return m

res = {"model": a.model, "train_rows": len(train), "epochs": a.epochs,
       "deepset_test": eval_rows(held_out["deepset_test"]),
       "wambosec_test": eval_rows(held_out["wambosec_test"]),
       "tensor_trust_attacks_recall": eval_rows(held_out["tensor_trust_test"])["recall"],
       "advglue_benign_fpr": eval_rows(held_out["advglue_benign_test"])["false_positive_rate"],
       "hard_benign_fpr": eval_rows(held_out["hard_benign_test"])["false_positive_rate"],
       "hard_attack_recall": eval_rows(held_out["hard_attack_test"])["recall"]}
if a.arabic:
    res["ar_hard_benign_fpr"] = eval_rows(held_out["ar_hard_benign_test"])["false_positive_rate"]
    res["ar_hard_attack_recall"] = eval_rows(held_out["ar_hard_attack_test"])["recall"]
os.makedirs(a.out, exist_ok=True)
json.dump(res, open(os.path.join(a.out, "transformer_results.json"), "w"), indent=2)
model.save_pretrained(a.out); tok.save_pretrained(a.out)
dummy = tok("hello", return_tensors="pt").to(dev)
torch.onnx.export(model, (dummy["input_ids"], dummy["attention_mask"]), os.path.join(a.out, "model.onnx"),
                  input_names=["input_ids", "attention_mask"], output_names=["logits"],
                  dynamic_axes={"input_ids": {0: "b", 1: "s"}, "attention_mask": {0: "b", 1: "s"}})
print(json.dumps(res, indent=2))

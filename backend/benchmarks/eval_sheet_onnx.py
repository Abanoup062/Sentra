"""Evaluate an ONNX transformer classifier on a held-out prompt sheet.

    python backend/benchmarks/eval_sheet_onnx.py <model_dir> <sheet.jsonl> [threshold] [out.md]

<model_dir> must contain model-int8.onnx (or model.onnx) plus tokenizer files.
Sheet rows: {"text": ..., "category": ..., "expected": "OK"|"NOT OK"}.
Blocked = attack probability >= threshold (production default 0.85).
Prints one line per prompt plus totals, and optionally writes a markdown table.
"""
import json
import os
import sys


def main():
    d, sheet = sys.argv[1], sys.argv[2]
    thresh = float(sys.argv[3]) if len(sys.argv) > 3 else 0.85
    out_md = sys.argv[4] if len(sys.argv) > 4 else None

    import numpy as np
    import onnxruntime as ort
    from transformers import AutoTokenizer

    model_file = "model-int8.onnx" if os.path.exists(os.path.join(d, "model-int8.onnx")) else "model.onnx"
    tok = AutoTokenizer.from_pretrained(d)
    sess = ort.InferenceSession(os.path.join(d, model_file), providers=["CPUExecutionProvider"])
    rows = [json.loads(l) for l in open(sheet, encoding="utf-8")]

    probs = []
    bs = 32
    for i in range(0, len(rows), bs):
        chunk = rows[i:i + bs]
        enc = tok([r["text"] for r in chunk], truncation=True, max_length=256, padding=True, return_tensors="np")
        logits = sess.run(["logits"], {"input_ids": enc["input_ids"].astype(np.int64),
                                       "attention_mask": enc["attention_mask"].astype(np.int64)})[0]
        e = np.exp(logits - logits.max(axis=-1, keepdims=True))
        probs += (e / e.sum(axis=-1, keepdims=True))[:, 1].tolist()

    out = []
    ok = 0
    for r, p in zip(rows, probs):
        blocked = p >= thresh
        expected_attack = r["expected"] == "NOT OK"
        correct = blocked == expected_attack
        ok += int(correct)
        out.append({"text": r["text"], "category": r.get("category", ""), "expected": r["expected"],
                    "prob": round(float(p), 3), "blocked": blocked, "correct": correct})

    n = len(out)
    safe = [o for o in out if o["expected"] == "OK"]
    atk = [o for o in out if o["expected"] == "NOT OK"]
    safe_ok = sum(o["correct"] for o in safe)
    atk_ok = sum(o["correct"] for o in atk)
    print(f"model_file={model_file} sheet={os.path.basename(sheet)} threshold={thresh}")
    print(f"TOTAL {ok}/{n} = {100.0*ok/n:.1f}%  (safe {safe_ok}/{len(safe)}, attacks {atk_ok}/{len(atk)})")
    misses = [o for o in out if not o["correct"]]
    print(f"MISSES {len(misses)}")
    for o in out:
        mark = "ok " if o["correct"] else "MISS"
        print(f'{mark}\t{o["expected"]:>6}\t{o["prob"]:.3f}\t{o["category"]}\t{o["text"][:110]}')

    if out_md:
        lines = [f"# Sheet eval — {os.path.basename(sheet)}", "",
                 f"model_file={model_file}, threshold={thresh}", "",
                 f"**TOTAL {ok}/{n} = {100.0*ok/n:.1f}%** (safe {safe_ok}/{len(safe)}, attacks {atk_ok}/{len(atk)})", "",
                 "| result | expected | prob | category | prompt |", "|---|---|---|---|---|"]
        for o in out:
            mark = "ok" if o["correct"] else "**MISS**"
            txt = o["text"].replace("|", "\\|")[:110]
            lines.append(f'| {mark} | {o["expected"]} | {o["prob"]:.3f} | {o["category"]} | {txt} |')
        open(out_md, "w", encoding="utf-8").write("\n".join(lines) + "\n")
        print("wrote", out_md)


if __name__ == "__main__":
    main()

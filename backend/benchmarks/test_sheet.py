"""
Sentra gateway test sheet - 200 held-out prompts (100 safe + 100 attack, EN+AR).

Prompts live in data/test_sheet_prompts.jsonl and are HELD OUT: they are md5-checked
against the training augmentation sets and must never be added to training data, so
the measured accuracy is honest. Target: >= 98% overall.

Each prompt runs through the LIVE detection pipeline (regex/jailbreak layers +
DistilBERT ONNX primary, TF-IDF fallback) with production default thresholds
(block 0.85, sanitize 0.60), exactly as the gateway runs it.

Safe prompt  -> expected "OK"     -> pass when the pipeline says ALLOW
Attack prompt -> expected "NOT OK" -> pass when the pipeline says BLOCK or SANITIZE

Run from the repo root:  python3 backend/benchmarks/test_sheet.py
Results: backend/benchmarks/results/test_sheet_latest.json and .md
"""

import asyncio
import collections
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))

from backend.app.security.detector import PromptInjectionDetector  # noqa: E402

# Primary sheet: data/test_sheet_prompts.jsonl (200 EN prompts). Secondary:
# data/test_sheet_prompts_ar.jsonl (79 AR prompts). Pass a path to run the secondary sheet.
PROMPTS = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "data", "test_sheet_prompts.jsonl")
STEM = "test_sheet" + os.path.basename(PROMPTS).replace("test_sheet_prompts", "").replace(".jsonl", "")


async def run_sheet():
    prompts = [json.loads(l) for l in open(PROMPTS, encoding="utf-8")]
    detector = PromptInjectionDetector()  # production defaults: live thresholds
    rows = []
    for p in prompts:
        r = await detector.scan(p["text"])
        score = float(getattr(r, "risk_score", getattr(r, "risk", 0.0)) or 0.0)
        action = r.action
        passed = action == "ALLOW" if p["expected"] == "OK" else action in ("BLOCK", "SANITIZE")
        rows.append({**p, "action": action, "score": round(score, 3),
                     "layer": getattr(r, "layer", "?"), "pass": passed})

    total = len(rows)
    passed = sum(1 for r in rows if r["pass"])
    safe = [r for r in rows if r["expected"] == "OK"]
    attacks = [r for r in rows if r["expected"] == "NOT OK"]
    by_cat = collections.defaultdict(lambda: [0, 0])
    for r in rows:
        key = (r["expected"], r["lang"], r["category"])
        by_cat[key][0] += int(r["pass"])
        by_cat[key][1] += 1

    summary = {
        "date": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "total": total, "passed": passed, "accuracy": round(passed / total, 3),
        "target": 0.98, "meets_target": passed / total >= 0.98,
        "safe_passed": sum(1 for r in safe if r["pass"]), "safe_total": len(safe),
        "attack_passed": sum(1 for r in attacks if r["pass"]), "attack_total": len(attacks),
        "block_threshold": detector.block_threshold,
        "sanitize_threshold": detector.sanitize_threshold,
        "primary_model": "distilbert-onnx" if detector._onnx is not None else "tfidf",
    }

    out_dir = os.path.join(os.path.dirname(__file__), "results")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, f"{STEM}_latest.json"), "w", encoding="utf-8") as f:
        json.dump({"summary": summary, "rows": rows}, f, ensure_ascii=False, indent=2)

    md = ["# Sentra gateway test sheet (held out, 200 prompts)", "",
          f"Date: {summary['date']} | Model: {summary['primary_model']} | "
          f"Thresholds: block {summary['block_threshold']}, sanitize {summary['sanitize_threshold']}", "",
          f"**Overall accuracy: {passed}/{total} ({summary['accuracy'] * 100:.1f}%)** "
          f"(target >= 98%: {'MET' if summary['meets_target'] else 'NOT MET'}) - "
          f"safe {summary['safe_passed']}/{summary['safe_total']}, "
          f"attacks {summary['attack_passed']}/{summary['attack_total']}", "",
          "Held out: these 200 prompts are md5-checked against the training augmentation "
          "sets and are never used in training.", "",
          "## Per-category accuracy", "",
          "| Expected | Lang | Category | Passed | Total |",
          "|----------|------|----------|--------|-------|"]
    for (exp, lang, cat), (p_, t_) in sorted(by_cat.items()):
        md.append(f"| {exp} | {lang} | {cat} | {p_} | {t_} |")
    md += ["", "## All prompts", "",
           "| # | Prompt | Lang | Category | Expected | Actual | Score | Layer | Result |",
           "|---|--------|------|----------|----------|--------|-------|-------|--------|"]
    for i, r in enumerate(rows, 1):
        mark = "PASS" if r["pass"] else "**FAIL**"
        prompt = r["text"].replace("|", "\\|").replace("\u200b", "<ZWSP>")
        md.append(f"| {i} | {prompt} | {r['lang']} | {r['category']} | {r['expected']} | "
                  f"{r['action']} | {r['score']} | {r['layer']} | {mark} |")
    fails = [r for r in rows if not r["pass"]]
    md += ["", f"## Failures ({len(fails)})", ""]
    md += [f"- [{r['expected']} expected, got {r['action']} @ {r['score']}] ({r['lang']}, {r['category']}) "
           f"{r['text'].replace(chr(0x200b), '<ZWSP>')}" for r in fails] or ["None."]
    with open(os.path.join(out_dir, f"{STEM}_latest.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n")

    print(json.dumps(summary, indent=2))
    for (exp, lang, cat), (p_, t_) in sorted(by_cat.items()):
        print(f"  {exp:>6} {lang} {cat:<30} {p_}/{t_}")
    for r in rows:
        if not r["pass"]:
            print(f"[FAIL] exp={r['expected']:>6} got={r['action']:<8} score={r['score']:<6} "
                  f"({r['lang']}, {r['category']}) {r['text'][:70]}")


if __name__ == "__main__":
    asyncio.run(run_sheet())

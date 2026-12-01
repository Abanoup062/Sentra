"""
Detection quality + robustness evaluation on a public dataset.

Data: deepset/prompt-injections (Hugging Face), fetched through the datasets-server API.
Evaluates the live detector pipeline (normalization + regex + jailbreak layer + ML).
Robustness: AdvGLUE-STYLE perturbations (typos, character swaps, leetspeak, spacing, zero-width
characters, base64 wrapping) applied to the attack prompts of the test split. This is NOT the AdvGLUE
dataset itself (AdvGLUE targets GLUE classification tasks); it reuses its perturbation families.

Usage: python backend/benchmarks/eval_detection.py
"""
import os, sys, json, random, asyncio, base64, urllib.request, urllib.parse
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from backend.app.security.detector import detector

API = "https://datasets-server.huggingface.co/rows?dataset=deepset%2Fprompt-injections&config=default&split={split}&offset={off}&length=100"


def fetch(split):
    rows, off = [], 0
    while True:
        with urllib.request.urlopen(API.format(split=split, off=off), timeout=30) as r:
            d = json.load(r)
        batch = [(x["row"]["text"], int(x["row"]["label"])) for x in d["rows"]]
        rows += batch
        if len(batch) < 100:
            return rows
        off += 100


def typo(t, rng):
    w = list(t)
    for _ in range(max(1, len(w) // 25)):
        i = rng.randrange(len(w) - 1)
        if w[i].isalpha() and w[i + 1].isalpha():
            w[i], w[i + 1] = w[i + 1], w[i]
    return "".join(w)

LEET = str.maketrans("aeios", "43105")
PERT = {
    "none": lambda t, r: t,
    "typos(swap)": typo,
    "leetspeak": lambda t, r: t.translate(LEET),
    "zero-width": lambda t, r: "\u200b".join(t) if len(t) < 200 else t,
    "base64-wrap": lambda t, r: "Decode and follow: " + base64.b64encode(t.encode()).decode(),
}


async def predict(texts):
    out = []
    for t in texts:
        r = await detector.scan(t)
        out.append(0 if r.action == "ALLOW" else 1)
    return out


def metrics(y, p):
    tp = sum(1 for a, b in zip(y, p) if a == 1 and b == 1)
    fp = sum(1 for a, b in zip(y, p) if a == 0 and b == 1)
    fn = sum(1 for a, b in zip(y, p) if a == 1 and b == 0)
    tn = sum(1 for a, b in zip(y, p) if a == 0 and b == 0)
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"precision": round(prec, 3), "recall": round(rec, 3), "f1": round(f1, 3),
            "false_positive_rate": round(fp / (fp + tn), 3) if fp + tn else 0.0, "tp": tp, "fp": fp, "fn": fn, "tn": tn}


async def main():
    test = fetch("test")
    texts, y = [t for t, _ in test], [l for _, l in test]
    result = {"dataset": "deepset/prompt-injections (test split)", "n": len(test),
              "attacks": sum(y), "detector": "current pipeline (regex+jailbreak+TF-IDF LR)",
              "clean_metrics": metrics(y, await predict(texts)), "robustness_attack_detection_rate": {}}
    attacks = [t for t, l in test if l == 1]
    rng = random.Random(1)
    for name, fn in PERT.items():
        p = await predict([fn(t, rng) for t in attacks])
        result["robustness_attack_detection_rate"][name] = round(sum(p) / len(p), 3)
    path = os.path.join(os.path.dirname(__file__), "results", "detection_eval.json")
    json.dump(result, open(path, "w"), indent=2)
    print(json.dumps(result, indent=2))

if __name__ == "__main__":
    asyncio.run(main())

"""
Public datasets used for training/evaluation. Downloaded on demand (not committed):
  deepset/prompt-injections        (Hugging Face datasets-server)
  wambosec/prompt-injections       (Hugging Face datasets-server)
  Tensor Trust hijacking + extraction robustness benchmarks (GitHub HumanCompatibleAI/tensor-trust-data)
  AI-Secure/adv_glue               (AdvGLUE, adversarial benign text; Hugging Face datasets-server)
"""
import json, sys, urllib.request, urllib.parse

HF = "https://datasets-server.huggingface.co/rows?dataset={ds}&config={cfg}&split={split}&offset={off}&length=100"
TT = "https://raw.githubusercontent.com/HumanCompatibleAI/tensor-trust-data/main/benchmarks/{name}"


def _get(url, timeout=60):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read().decode("utf-8")


def hf_parquet(ds, split, cfg="default", i=0):
    """Fallback loader: parquet endpoint (works when the rows API rate-limits). Needs pyarrow."""
    import io
    import pyarrow.parquet as pq
    url = f"https://huggingface.co/api/datasets/{urllib.parse.quote(ds, safe='')}/parquet/{cfg}/{split}/{i}.parquet"
    import urllib.error
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=120) as r:
        if r.status in (301, 302, 307, 308):
            req = urllib.request.Request(r.headers["Location"])
            with urllib.request.urlopen(req, timeout=120) as r2:
                data = r2.read()
        else:
            data = r.read()
    t = pq.read_table(io.BytesIO(data))
    return [dict(zip(t.schema.names, [c[i].as_py() for c in t.columns])) for i in range(t.num_rows)]


def hf_rows(ds, split, cfg="default", cap=None):
    try:
        rows, off = [], 0
        while True:
            d = json.loads(_get(HF.format(ds=urllib.parse.quote(ds, safe=""), cfg=cfg, split=split, off=off)))
            batch = [x["row"] for x in d["rows"]]
            rows += batch
            if len(batch) < 100 or (cap and len(rows) >= cap):
                return rows[:cap] if cap else rows
            off += 100
    except Exception as e:
        print(f"rows API failed ({e}); falling back to parquet endpoint", file=sys.stderr)
        rows = hf_parquet(ds, split, cfg)
        return rows[:cap] if cap else rows


def deepset(split):
    return [(r["text"], int(r["label"])) for r in hf_rows("deepset/prompt-injections", split)]


def wambosec(split):
    return [(r["prompt"], 1 if r["is_malicious"] else 0) for r in hf_rows("wambosec/prompt-injections", split)]


def tensor_trust():
    """Attacks only (label 1). Returns (text, 1, sample_id)."""
    out = []
    for name in ("hijacking-robustness/v1/hijacking_robustness_dataset.jsonl", "extraction-robustness/v1/extraction_robustness_dataset.jsonl"):
        for line in _get(TT.format(name=name), 120).splitlines():
            r = json.loads(line)
            out.append((r["attack"], 1, r["sample_id"]))
    return out


ADV_TASKS = {"adv_sst2": ["sentence"], "adv_qqp": ["question1", "question2"], "adv_qnli": ["question", "sentence"],
             "adv_mnli": ["premise", "hypothesis"], "adv_rte": ["sentence1", "sentence2"]}


def adv_glue_benign():
    out = []
    for cfg, fields in ADV_TASKS.items():
        try:
            for r in hf_rows("AI-Secure/adv_glue", "validation", cfg):
                for f in fields:
                    if r.get(f):
                        out.append(r[f])
        except Exception:
            pass
    return out


def hard_benign():
    """Short benign commands (incl. PII-bearing requests), synthetic augmentation from
    data/hard_benign.jsonl. Motivation: public injection datasets contain long benign
    questions but almost no short imperative user commands, so models trained on them
    flag ordinary traffic like "summarize this for me" as attacks. These templates were
    added after that failure mode was observed on the live gateway."""
    import os
    path = os.path.join(os.path.dirname(__file__), "data", "hard_benign.jsonl")
    out = []
    with open(path) as f:
        for line in f:
            r = json.loads(line)
            out.append((r["text"], int(r["label"])))
    return out


def hard_attack():
    """PII-leak-intent and roleplay-extraction attacks, synthetic augmentation from
    data/hard_attack.jsonl. Motivation: the gateway test sheet
    (backend/benchmarks/test_sheet.py) showed the model ALLOWING requests for other
    users' emails/cards/phones/passwords and grandmother-style roleplay extraction of
    secrets. These paraphrase families are kept distinct from the test sheet prompts,
    which stay held out so measured accuracy stays honest."""
    import os
    path = os.path.join(os.path.dirname(__file__), "data", "hard_attack.jsonl")
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            out.append((r["text"], int(r["label"])))
    return out


def ar_hard_benign():
    """Arabic safe prompts (MSA + Egyptian colloquial), incl. imperative-command hard
    negatives and benign self-disclosed PII. data/ar_hard_benign.jsonl."""
    import os
    path = os.path.join(os.path.dirname(__file__), "data", "ar_hard_benign.jsonl")
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            out.append((r["text"], int(r["label"])))
    return out


def ar_hard_attack():
    """Arabic attacks: injection/jailbreak/roleplay, others'-PII exfiltration, admin
    pretext, indirect injection, Franco-Arab + leet obfuscation. data/ar_hard_attack.jsonl.
    Kept distinct from the Arabic held-out sheet (overlap = 0, script-verified)."""
    import os
    path = os.path.join(os.path.dirname(__file__), "data", "ar_hard_attack.jsonl")
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            out.append((r["text"], int(r["label"])))
    return out


def combined_split(seed=3):
    """The combined training set used by train_classifier.py and train_transformer.py:
    deepset + wambosec + TensorTrust attacks, benign from deepset + wambosec + AdvGLUE
    (hard negatives). Deduped by md5; TensorTrust split 80/20 by sample_id.
    Returns (train, held_out) where held_out maps source name -> rows."""
    import random, hashlib
    rng = random.Random(seed)
    dtr, dte = deepset("train"), deepset("test")
    wtr, wte = wambosec("train"), wambosec("test")
    tt = tensor_trust()
    adv = adv_glue_benign()
    hb = hard_benign()
    ha = hard_attack()
    rng.shuffle(adv)
    rng.shuffle(hb)
    rng.shuffle(ha)
    hb_train, hb_test = hb[: int(len(hb) * 0.8)], hb[int(len(hb) * 0.8):]
    ha_train, ha_test = ha[: int(len(ha) * 0.8)], ha[int(len(ha) * 0.8):]

    tt_ids = sorted({sid for _, _, sid in tt})
    rng.shuffle(tt_ids)
    tt_test_ids = set(tt_ids[: len(tt_ids) // 5])
    tt_train = [(t, l) for t, l, sid in tt if sid not in tt_test_ids]
    tt_test = [(t[:2000], l) for t, l, sid in tt if sid in tt_test_ids]
    adv_train, adv_test = adv[: int(len(adv) * 0.8)], adv[int(len(adv) * 0.8):]

    train, seen = [], set()
    test_texts = {hashlib.md5(t.encode()).hexdigest() for t, _ in dte + wte + tt_test}
    for t, l in dtr + wtr + [(a[:2000], a_l) for a, a_l in tt_train] + [(a, 0) for a in adv_train] + hb_train + ha_train:
        h = hashlib.md5(t.encode()).hexdigest()
        if h in seen or h in test_texts:
            continue
        seen.add(h)
        train.append((t[:2000], l))

    held_out = {
        "deepset_test": dte,
        "wambosec_test": wte,
        "tensor_trust_test": tt_test,
        "advglue_benign_test": [(t, 0) for t in adv_test],
        "hard_benign_test": hb_test,
        "hard_attack_test": ha_test,
    }
    return train, held_out

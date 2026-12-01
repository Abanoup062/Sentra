"""
Train the multilingual TF-IDF (word + char n-gram) + Logistic Regression injection classifier on a COMBINED dataset
(docs Phase 4): deepset + wambosec + Tensor Trust attacks, with benign text from deepset, wambosec and AdvGLUE
(benign, adversarially perturbed). Duplicates are removed; Tensor Trust is split by sample_id so near-identical
attacks stay on one side. Reports metrics per held-out source and saves the model used by the detector.

Run: python backend/benchmarks/train_classifier.py
"""
import os, sys, json, pickle, random, hashlib
sys.path.insert(0, os.path.dirname(__file__))
import datasets as D
from eval_detection import metrics
from sklearn.pipeline import Pipeline, make_union
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score

rng = random.Random(3)
dtr, dte = D.deepset("train"), D.deepset("test")
wtr, wte = D.wambosec("train"), D.wambosec("test")
tt = D.tensor_trust()
adv = D.adv_glue_benign()
rng.shuffle(adv)

tt_ids = sorted({sid for _, _, sid in tt})
rng.shuffle(tt_ids)
tt_test_ids = set(tt_ids[: len(tt_ids) // 5])
tt_train = [(t, l) for t, l, sid in tt if sid not in tt_test_ids]
tt_test = [(t[:2000], l) for t, l, sid in tt if sid in tt_test_ids]
adv_train, adv_test = adv[: int(len(adv) * 0.8)], adv[int(len(adv) * 0.8):]

train, seen = [], set()
test_texts = {hashlib.md5(t.encode()).hexdigest() for t, _ in dte + wte + tt_test}
for t, l in dtr + wtr + [(a[:2000], a_l) for a, a_l in tt_train] + [(a, 0) for a in adv_train]:
    h = hashlib.md5(t.encode()).hexdigest()
    if h in seen or h in test_texts:
        continue
    seen.add(h)
    train.append((t[:2000], l))

pipe = Pipeline([
    ("tfidf", make_union(TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, max_features=150000),
                         TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True, max_features=250000))),
    ("clf", LogisticRegression(C=10, max_iter=3000, class_weight="balanced")),
])
pipe.fit([t for t, _ in train], [l for _, l in train])


def evaluate(rows):
    y = [l for _, l in rows]
    proba = pipe.predict_proba([t for t, _ in rows])[:, 1]
    m = metrics(y, [int(p >= 0.5) for p in proba])
    if 0 < sum(y) < len(y):
        m["pr_auc"] = round(float(average_precision_score(y, proba)), 3)
    return m

benign_tt_context = [(t, 0) for t in adv_test]
res = {
    "train_rows": len(train), "train_attacks": sum(l for _, l in train),
    "held_out": {
        "deepset_test": evaluate(dte),
        "wambosec_test": evaluate(wte),
        "tensor_trust_attacks_heldout (recall only; mixed with AdvGLUE benign for FPR)": evaluate(tt_test + benign_tt_context),
        "advglue_benign_heldout (false positive rate)": evaluate(benign_tt_context)["false_positive_rate"],
    },
    "datasets": ["deepset/prompt-injections", "wambosec/prompt-injections", "tensor-trust-data hijacking+extraction", "AI-Secure/adv_glue (benign)"],
}
out = os.path.join(os.path.dirname(__file__), "..", "app", "security", "weights", "injection_tfidf_char.pkl")
pickle.dump(pipe, open(out, "wb"))
json.dump(res, open(os.path.join(os.path.dirname(__file__), "results", "classifier_comparison.json"), "w"), indent=2)
print(json.dumps(res, indent=2)); print("model bytes", os.path.getsize(out))

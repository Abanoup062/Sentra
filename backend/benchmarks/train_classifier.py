"""
Train a stronger CPU classifier on deepset/prompt-injections (train split) and evaluate on its held-out test split.
Model: TF-IDF (word 1-2grams + char 2-5grams, language independent) + Logistic Regression.
Saves backend/app/security/weights/injection_tfidf_char.pkl (used by the detector when present) and
benchmarks/results/classifier_comparison.json.

This is the CPU-feasible stand-in for the DistilBERT row; see train_transformer.py for the transformer path.
"""
import os, sys, json, pickle
sys.path.insert(0, os.path.dirname(__file__))
from eval_detection import fetch, metrics
from sklearn.pipeline import Pipeline, make_union
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score

train, test = fetch("train"), fetch("test")
Xtr, ytr = [t for t, _ in train], [l for _, l in train]
Xte, yte = [t for t, _ in test], [l for _, l in test]
pipe = Pipeline([
    ("tfidf", make_union(TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, lowercase=True),
                         TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True, lowercase=True))),
    ("clf", LogisticRegression(C=10, max_iter=2000, class_weight="balanced")),
])
pipe.fit(Xtr, ytr)
proba = pipe.predict_proba(Xte)[:, 1]
res = {"train_n": len(train), "test_n": len(test),
       "test_metrics_at_0.5": metrics(yte, [int(p >= 0.5) for p in proba]),
       "pr_auc": round(float(average_precision_score(yte, proba)), 3)}
out = os.path.join(os.path.dirname(__file__), "..", "app", "security", "weights", "injection_tfidf_char.pkl")
pickle.dump(pipe, open(out, "wb"))
json.dump(res, open(os.path.join(os.path.dirname(__file__), "results", "classifier_comparison.json"), "w"), indent=2)
print(json.dumps(res, indent=2))

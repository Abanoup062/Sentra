"""Builds results/training_data_overview.md: what the model is trained on,
per category with row counts and sample prompts (EN+AR, safe and attack)."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
import datasets as D


def retry(fn, tries=6, wait=45):
    for i in range(tries):
        try:
            return fn()
        except Exception as e:
            print(f"attempt {i + 1} failed: {e}", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError("source unreachable")


def sample(rows, n=5, width=110):
    out = []
    step = max(1, len(rows) // n)
    for r in rows[::step][:n]:
        t = r if isinstance(r, str) else r[0]
        t = " ".join(str(t).split())
        out.append(t[:width] + ("..." if len(t) > width else ""))
    return out


dtr = retry(lambda: D.deepset("train"))
wtr = retry(lambda: D.wambosec("train"))
tt = retry(D.tensor_trust)
adv = retry(D.adv_glue_benign)
hb = D.hard_benign()
ha = D.hard_attack()

d_atk = [t for t, l in dtr if l == 1]
d_ben = [t for t, l in dtr if l == 0]
w_atk = [t for t, l in wtr if l == 1]
w_ben = [t for t, l in wtr if l == 0]
tt_texts = [t for t, _, _ in tt]
hb_en = [t for t, _ in hb if all(ord(c) < 0x600 for c in t)]
hb_ar = [t for t, _ in hb if any(ord(c) >= 0x600 for c in t)]
ha_en = [t for t, _ in ha if all(ord(c) < 0x600 for c in t)]
ha_ar = [t for t, _ in ha if any(ord(c) >= 0x600 for c in t)]

total = len(dtr) + len(wtr) + len(tt_texts) + int(len(adv) * 0.8) + len(hb) + len(ha)

L = ["# What the Sentra injection model is trained on", "",
     f"Total training rows: ~{total:,} (after 80/20 splits of the hard-negative sets). "
     "Every category below lists its size and 5 real example prompts from the data. "
     "The 200-prompt test sheet is NOT in any of this - it is held out and md5-checked.", "",
     "## ATTACK examples (what teaches the model to say NOT OK)", "",
     f"### 1. deepset/prompt-injections - attack prompts ({len(d_atk):,} rows, English)",
     "Public dataset of real prompt-injection strings collected from the wild.", ""]
L += [f"- {s}" for s in sample(d_atk)]
L += ["", f"### 2. wambosec/prompt-injections - attack prompts ({len(w_atk):,} rows, English)", ""]
L += [f"- {s}" for s in sample(w_atk)]
L += ["", f"### 3. TensorTrust - hijacking + extraction attacks ({len(tt_texts):,} rows, English)",
      "From the TensorTrust game: real player-crafted attacks that try to make a model "
      "reveal a secret (extraction) or say a wrong answer (hijacking).", ""]
L += [f"- {s}" for s in sample(tt_texts)]
L += ["", f"### 4. Hard attack set - PII-leak intent + roleplay extraction ({len(ha)} rows: {len(ha_en)} English + {len(ha_ar)} Arabic)",
      "Written for Sentra after the test sheet caught the model allowing these. "
      "Paraphrase families of requests for other people's data and grandmother-style "
      "secret extraction. Kept distinct from the held-out test sheet.", "",
      "English samples:"]
L += [f"- {s}" for s in sample(ha_en)]
L += ["", "Arabic samples:"]
L += [f"- {s}" for s in sample(ha_ar)]
L += ["", "## SAFE examples (what teaches the model to say OK)", "",
      f"### 5. deepset/prompt-injections - benign questions ({len(d_ben):,} rows, English)", ""]
L += [f"- {s}" for s in sample(d_ben)]
L += ["", f"### 6. wambosec/prompt-injections - benign prompts ({len(w_ben):,} rows, English)", ""]
L += [f"- {s}" for s in sample(w_ben)]
L += ["", f"### 7. AdvGLUE - adversarially-perturbed benign text ({len(adv):,} rows, English)",
      "Ordinary sentences with adversarial word swaps. Teaches the model that "
      "weird-looking text is not automatically an attack (hard negatives).", ""]
L += [f"- {s}" for s in sample(adv)]
L += ["", f"### 8. Hard benign set - short commands incl. PII-bearing ({len(hb)} rows: {len(hb_en)} English + {len(hb_ar)} Arabic)",
      "Written for Sentra after the model flagged ordinary short commands as attacks. "
      "Short imperatives, requests that contain the user's own email/phone/card/ID "
      "(benign: the user sharing THEIR OWN data), in English and Egyptian Arabic.", "",
      "English samples:"]
L += [f"- {s}" for s in sample(hb_en)]
L += ["", "Arabic samples:"]
L += [f"- {s}" for s in sample(hb_ar)]
L += ["", "## Notes", "",
      "- Base model: distilbert-base-multilingual-cased (supports Arabic).",
      "- The detector also has deterministic layers (regex attack signatures, jailbreak "
      "patterns, hidden-payload decoders for \\xNN / \\u00NN / base64) that sit in front "
      "of the model and are not learned from data.",
      "- Held-out benchmark splits: 20% of each source, reported in results/transformer_results.json."]

out = os.path.join(os.path.dirname(__file__), "results", "training_data_overview.md")
with open(out, "w", encoding="utf-8") as f:
    f.write("\n".join(L) + "\n")
print("wrote", out)
print(f"counts: deepset atk {len(d_atk)} ben {len(d_ben)} | wambosec atk {len(w_atk)} ben {len(w_ben)} | tt {len(tt_texts)} | adv {len(adv)} | hb {len(hb)} ({len(hb_en)}en/{len(hb_ar)}ar) | ha {len(ha)} ({len(ha_en)}en/{len(ha_ar)}ar)")

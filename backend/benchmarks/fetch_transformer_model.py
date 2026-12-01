"""
Download the fine-tuned DistilBERT (int8 ONNX) injection classifier into
backend/app/security/weights/transformer/ so the detector uses it as its primary model.

    python backend/benchmarks/fetch_transformer_model.py

Source: the transformer-v1 release of this fork (produced by the
publish-transformer-model GitHub Actions workflow). Override with
SENTRA_TRANSFORMER_BASE for a different release/mirror.

Without the model the detector automatically falls back to the TF-IDF pickle,
so this step is optional but recommended.
"""
import os
import sys
import urllib.request

BASE = os.environ.get(
    "SENTRA_TRANSFORMER_BASE",
    "https://github.com/Abanoup062/Sentra/releases/download/transformer-v1",
)
FILES = ["model-int8.onnx", "tokenizer.json", "tokenizer_config.json", "special_tokens_map.json", "added_tokens.json", "vocab.txt"]
DEST = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "app", "security", "weights", "transformer"))


def main():
    os.makedirs(DEST, exist_ok=True)
    for f in FILES:
        url = f"{BASE}/{f}"
        path = os.path.join(DEST, f)
        print(f"downloading {url}")
        req = urllib.request.Request(url, headers={"User-Agent": "sentra-fetch"})
        try:
            with urllib.request.urlopen(req, timeout=600) as r, open(path, "wb") as out:
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    out.write(chunk)
            print(f"  -> {path} ({os.path.getsize(path) / 1e6:.1f} MB)")
        except Exception as e:
            if f in ("added_tokens.json", "vocab.txt"):
                print(f"  optional file missing on release, skipped: {f} ({e})")
                if os.path.exists(path):
                    os.remove(path)
                continue
            raise
    print("done. The detector will now use DistilBERT (int8 ONNX) as its primary model.")


if __name__ == "__main__":
    sys.exit(main())

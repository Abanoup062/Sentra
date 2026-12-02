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
# Files the detector's ONNX scorer actually needs (config.json helps AutoTokenizer metadata).
REQUIRED_FILES = ["model-int8.onnx", "tokenizer.json", "tokenizer_config.json", "config.json", "transformer_int8_results.json"]
# Extra tokenizer files some models ship; harmless when absent from the release.
OPTIONAL_FILES = ["special_tokens_map.json", "added_tokens.json", "vocab.txt"]
FILES = REQUIRED_FILES + OPTIONAL_FILES
DEST = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "app", "security", "weights", "transformer" + os.environ.get("SENTRA_TRANSFORMER_DEST_SUFFIX", "")))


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
            if os.path.exists(path):
                os.remove(path)
            if f in OPTIONAL_FILES:
                print(f"  optional file missing on release, skipped: {f} ({e})")
                continue
            print(f"  ERROR: required file {f} could not be downloaded: {e}")
            raise SystemExit(1)
    print("done. The detector will now use DistilBERT (int8 ONNX) as its primary model.")


if __name__ == "__main__":
    sys.exit(main())

# redeploy marker: serve transformer-v1 release refreshed 2026-12-02 (EN v3 int8)
# redeploy marker: transformer-ar-v1 release refreshed 2026-12-03 (AR v4 int8, multilingual base)

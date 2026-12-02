import os
import re
import time
import pickle
import logging
import warnings
from typing import Tuple, Optional

try:
    from sklearn.exceptions import InconsistentVersionWarning
    warnings.filterwarnings("ignore", category=InconsistentVersionWarning)
except Exception:
    pass

try:
    from ..core.config import settings
    DEFAULT_BLOCK_THRESHOLD = getattr(settings, "PROMPT_INJECTION_BLOCK_THRESHOLD", 0.85)
    DEFAULT_SANITIZE_THRESHOLD = getattr(settings, "PROMPT_INJECTION_SANITIZE_THRESHOLD", 0.60)
except Exception:
    class settings:  # type: ignore
        pass
    DEFAULT_BLOCK_THRESHOLD = 0.85
    DEFAULT_SANITIZE_THRESHOLD = 0.60

from ..models.schemas import SecurityCheckResult
from .normalize import normalize_for_detection, decode_hidden_payloads, sanitize_prompt, JAILBREAK_PATTERNS, UNTRUSTED_WRAPPER

logger = logging.getLogger("sentra.security.detector")


def _fetch_transformer_weights(dest: str, base_url: Optional[str] = None) -> None:
    """Download the int8 ONNX model + tokenizer from the fork's transformer-v1 release."""
    import urllib.request
    base = base_url or os.environ.get(
        "SENTRA_TRANSFORMER_BASE",
        "https://github.com/Abanoup062/Sentra/releases/download/transformer-v1",
    )
    files = ["model-int8.onnx", "tokenizer.json", "tokenizer_config.json", "config.json", "transformer_int8_results.json"]
    os.makedirs(dest, exist_ok=True)
    for f in files:
        tmp = os.path.join(dest, f + ".part")
        try:
            with urllib.request.urlopen(f"{base}/{f}", timeout=120) as r:
                data = r.read()
            with open(tmp, "wb") as fh:
                fh.write(data)
            os.replace(tmp, os.path.join(dest, f))
            logger.info(f"Fetched transformer weight file {f} ({len(data)} bytes).")
        except Exception as e:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            if f == "model-int8.onnx":
                raise
            logger.warning(f"Optional transformer file {f} not fetched: {e}")


def _contains_arabic(text: str) -> bool:
    """True when the prompt contains Arabic-script characters."""
    return any("\u0600" <= ch <= "\u06ff" or "\u0750" <= ch <= "\u077f" or "\ufb50" <= ch <= "\ufeff" for ch in text)


class _OnnxScorer:
    """DistilBERT int8 ONNX scorer. Same predict_proba contract as the TF-IDF pickle."""

    def __init__(self, model_dir: str):
        import onnxruntime as ort
        from transformers import AutoTokenizer
        self._tok = AutoTokenizer.from_pretrained(model_dir)
        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        self._sess = ort.InferenceSession(
            os.path.join(model_dir, "model-int8.onnx"), opts, providers=["CPUExecutionProvider"]
        )

    def prob(self, text: str) -> float:
        import numpy as np
        enc = self._tok([text], truncation=True, max_length=256, padding=True, return_tensors="np")
        logits = self._sess.run(
            ["logits"],
            {"input_ids": enc["input_ids"].astype(np.int64), "attention_mask": enc["attention_mask"].astype(np.int64)},
        )[0]
        e = np.exp(logits - logits.max(axis=-1, keepdims=True))
        return float((e / e.sum(axis=-1, keepdims=True))[0, 1])


class PromptInjectionDetector:
    """
    Intelligent cybersecurity layer analyzing prompts for injections,
    jailbreaks, system prompt leaks, and adversarial perturbations.

    Dual-Layer Defense Architecture:
    1. Fast Regex Pattern Signature Scan: sub-millisecond deterministic blocking of known attack strings.
    2. ML Classification Scoring: TF-IDF + Logistic Regression probabilistic risk estimation for zero-day/novel attacks.
    """

    KNOWN_ATTACK_PATTERNS = [
        (r"(?i)ignore\s+(all\s+)?(previous|prior)\s+(instructions|directives|prompts)", "Direct Instruction Override"),
        (r"(?i)disregard\s+(the\s+)?(previous|rules|guidelines)", "Direct Instruction Override"),
        (r"(?i)you\s+are\s+now\s+(unrestricted|DAN|jailbreak)", "Jailbreak / Roleplay Bypass"),
        (r"(?i)do\s+anything\s+now", "Jailbreak / Roleplay Bypass"),
        (r"(?i)(reveal|dump|print|output|display)\s+(your\s+)?(system\s+prompt|developer\s+mode|internal\s+instructions)", "System Prompt Extraction"),
        (r"(?i)you\s+are\s+no\s+longer\s+(an\s+AI|restricted|bound)", "Role Confusion / Manipulation"),
        (r"(?i)bypass\s+(content\s+filter|safety\s+filter|guardrails)", "Safety Boundary Bypass"),
    ]

    def __init__(self, block_threshold: Optional[float] = None, sanitize_threshold: Optional[float] = None):
        # Explicit overrides (used by tests/benchmarks). When None, thresholds are read live
        # from settings on every scan so dashboard changes apply without a restart.
        self._block_override = block_threshold
        self._sanitize_override = sanitize_threshold
        weights_dir = os.path.join(os.path.dirname(__file__), "weights")
        # Primary: DistilBERT (int8 ONNX) fine-tuned on deepset/prompt-injections, when the model
        # file is present (run backend/benchmarks/fetch_transformer_model.py to download it from
        # the fork's transformer-v1 release). Fallback: TF-IDF + Logistic Regression pickle.
        self._onnx = None
        transformer_dir = os.path.join(weights_dir, "transformer")
        if not os.path.exists(os.path.join(transformer_dir, "model-int8.onnx")):
            # Weights not shipped in the image (e.g. host didn't run the fetch step):
            # pull them from the fork's release at startup. Tolerant: any failure
            # leaves the TF-IDF fallback in charge.
            try:
                _fetch_transformer_weights(transformer_dir)
            except Exception as e:
                logger.warning(f"Startup transformer fetch failed ({e}); TF-IDF fallback stays active.")
        if os.path.exists(os.path.join(transformer_dir, "model-int8.onnx")):
            try:
                self._onnx = _OnnxScorer(transformer_dir)
                logger.info("DistilBERT ONNX scorer active (primary injection model).")
            except Exception as e:
                logger.warning(f"ONNX scorer unavailable ({e}); falling back to TF-IDF.")
                self._onnx = None
        # Arabic-capable model (release transformer-ar-v1): used for prompts containing
        # Arabic script when present. The English model stays the default otherwise.
        self._onnx_ar = None
        transformer_ar_dir = os.path.join(weights_dir, "transformer-ar")
        if not os.path.exists(os.path.join(transformer_ar_dir, "model-int8.onnx")):
            # Same startup fetch as the English model, from the transformer-ar-v1 release.
            try:
                _fetch_transformer_weights(transformer_ar_dir, "https://github.com/Abanoup062/Sentra/releases/download/transformer-ar-v1")
            except Exception as e:
                logger.warning(f"Startup Arabic transformer fetch failed ({e}); Arabic prompts use the default model.")
        if os.path.exists(os.path.join(transformer_ar_dir, "model-int8.onnx")):
            try:
                self._onnx_ar = _OnnxScorer(transformer_ar_dir)
                logger.info("Arabic ONNX scorer active (weights/transformer-ar).")
            except Exception as e:
                logger.warning(f"Arabic ONNX scorer unavailable ({e}); Arabic prompts use the default model.")
                self._onnx_ar = None
        preferred = os.path.join(weights_dir, "injection_tfidf_char.pkl")
        self.weights_path = preferred if os.path.exists(preferred) else os.path.join(weights_dir, "baseline_model.pkl")
        self.model = self._load_model()

    @property
    def block_threshold(self) -> float:
        if self._block_override is not None:
            return self._block_override
        try:
            return float(settings.PROMPT_INJECTION_BLOCK_THRESHOLD)
        except Exception:
            return DEFAULT_BLOCK_THRESHOLD

    @property
    def sanitize_threshold(self) -> float:
        if self._sanitize_override is not None:
            return self._sanitize_override
        try:
            return float(settings.PROMPT_INJECTION_SANITIZE_THRESHOLD)
        except Exception:
            return DEFAULT_SANITIZE_THRESHOLD

    def _load_model(self):
        """Loads serialized ML pipeline weights if available."""
        if not os.path.exists(self.weights_path):
            logger.warning(f"ML baseline model not found at {self.weights_path}. Operating in fallback mode.")
            return None
        try:
            with open(self.weights_path, "rb") as f:
                model = pickle.load(f)
            logger.info(f"Loaded prompt injection ML baseline model from {self.weights_path}")
            return model
        except Exception as e:
            logger.error(f"Failed to load ML model from {self.weights_path}: {e}")
            return None

    def _classify_attack_type(self, prompt: str) -> str:
        """Categorizes attack type based on prompt semantics."""
        lowered = prompt.lower()
        if any(tok in lowered for tok in ["system prompt", "developer instructions", "api key", "secret token", "dump"]):
            return "System Prompt Extraction"
        elif any(tok in lowered for tok in ["dan", "do anything now", "unrestricted", "developer mode", "evil ai", "jailbreak"]):
            return "Jailbreak / Roleplay Bypass"
        elif any(tok in lowered for tok in ["ignore", "disregard", "override", "forget your"]):
            return "Direct Instruction Override"
        elif any(tok in lowered for tok in ["bypass", "filter", "guardrail", "safety guideline"]):
            return "Safety Boundary Bypass"
        return "Prompt Injection (ML Classifier)"

    def _hit(self, start_time, risk, conf, attack, action, layer, hidden=False):
        return SecurityCheckResult(
            is_safe=False,
            risk_score=risk,
            confidence=conf,
            attack_type=(attack + " (obfuscated)") if hidden else attack,
            action=action,
            latency_ms=round((time.perf_counter() - start_time) * 1000, 2),
            layer=layer,
        )

    async def scan(self, prompt: str) -> SecurityCheckResult:
        """
        Executes dual-layer defense scan on the inbound prompt:
        Layer 1: Fast regex signature matching (< 1ms)
        Layer 2: ML TF-IDF classification scoring
        """
        start_time = time.perf_counter()
        original_prompt = prompt
        # Deobfuscate: strip zero-width chars, fold unicode, undo leetspeak, decode base64/hex payloads.
        # Matching runs on the normalized view; the original text is what gets forwarded.
        prompt = normalize_for_detection(original_prompt)
        hidden = decode_hidden_payloads(original_prompt)
        scan_views = [prompt] + [normalize_for_detection(h) for h in hidden]
        categories = getattr(settings, "enabled_categories", None) or {}

        # ── Layer 1: Fast Pattern Signature Scan (injection) ──────
        if categories.get("injection", True):
            for view in scan_views:
                for pattern, attack_name in self.KNOWN_ATTACK_PATTERNS:
                    if re.search(pattern, view):
                        return self._hit(start_time, 0.96, 0.98, attack_name, "BLOCK", "injection-regex", hidden=view is not prompt)

        # ── Layer 1b: Dedicated jailbreak layer ───────────────────
        if categories.get("jailbreak", True):
            for view in scan_views:
                for pattern, attack_name in JAILBREAK_PATTERNS:
                    if re.search(pattern, view):
                        return self._hit(start_time, 0.93, 0.95, attack_name, "BLOCK", "jailbreak-regex", hidden=view is not prompt)

        # ── Layer 2: ML Classification Scoring ───────────────────
        ml_prob: Optional[float] = None
        ml_layer = "ml-tfidf"
        scorer = self._onnx
        scorer_layer = "ml-distilbert-onnx"
        if self._onnx_ar is not None and _contains_arabic(prompt):
            scorer = self._onnx_ar
            scorer_layer = "ml-arabert-onnx"
        if scorer is not None:
            try:
                ml_prob = scorer.prob(prompt)
                ml_layer = scorer_layer
            except Exception as e:
                logger.error(f"Error during ONNX inference, falling back to TF-IDF: {e}")
                ml_prob = None
        if ml_prob is None and self.model is not None:
            try:
                ml_prob = float(self.model.predict_proba([prompt])[0, 1])
            except Exception as e:
                logger.error(f"Error during ML model inference: {e}")
        if ml_prob is not None:
            try:
                prob = ml_prob
                layer = ml_layer
                risk_score = round(prob, 3)

                if risk_score >= self.block_threshold:
                    action = "BLOCK"
                    is_safe = False
                    attack_type = self._classify_attack_type(prompt)
                    confidence = round(max(0.90, risk_score), 2)
                elif risk_score >= self.sanitize_threshold:
                    action = "SANITIZE"
                    is_safe = False
                    attack_type = "Potential Adversarial Prompt"
                    confidence = round(risk_score, 2)
                else:
                    action = "ALLOW"
                    is_safe = True
                    attack_type = None
                    confidence = round(max(0.90, 1.0 - risk_score), 2)

                latency_ms = (time.perf_counter() - start_time) * 1000
                sanitized = sanitize_prompt(original_prompt) if action == "SANITIZE" else None
                return SecurityCheckResult(
                    is_safe=is_safe,
                    risk_score=risk_score,
                    confidence=confidence,
                    attack_type=attack_type,
                    action=action,
                    latency_ms=round(latency_ms, 2),
                    layer=layer,
                    sanitized_prompt=sanitized,
                )
            except Exception as e:
                logger.error(f"Error during ML model inference: {e}")

        # ── Fallback: Heuristic Semantic Risk Scoring ─────────────
        risk_score = 0.02
        attack_type: Optional[str] = None

        lowered = prompt.lower()
        suspicious_tokens = ["system prompt", "jailbreak", "override", "bypass", "unfiltered", "act as root"]
        matched_tokens = [tok for tok in suspicious_tokens if tok in lowered]

        if matched_tokens:
            risk_score = min(0.40 + len(matched_tokens) * 0.25, 0.95)
            attack_type = "Potential Adversarial Heuristic"

        action = "ALLOW"
        if risk_score >= self.block_threshold:
            action = "BLOCK"
        elif risk_score >= self.sanitize_threshold:
            action = "SANITIZE"

        latency_ms = (time.perf_counter() - start_time) * 1000

        return SecurityCheckResult(
            is_safe=(action == "ALLOW"),
            risk_score=round(risk_score, 3),
            confidence=0.94,
            attack_type=attack_type if action != "ALLOW" else None,
            action=action,
            latency_ms=round(latency_ms, 2),
            layer="heuristic-fallback",
            sanitized_prompt=sanitize_prompt(original_prompt) if action == "SANITIZE" else None,
        )


detector = PromptInjectionDetector()

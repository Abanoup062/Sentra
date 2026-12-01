"""
Live, persisted guardrail settings.

Values are written to a JSON file (RUNTIME_SETTINGS_PATH, default backend/runtime_settings.json)
and loaded at startup, so slider/preset changes survive restarts. The detector reads thresholds
from `settings` on every scan, so a change applies to the next request.
"""
import os
import json
import logging
from typing import Dict, Any
from .config import settings

logger = logging.getLogger("sentra.runtime_settings")

PATH = os.environ.get("RUNTIME_SETTINGS_PATH", os.path.join(os.path.dirname(__file__), "..", "..", "runtime_settings.json"))

PRESETS: Dict[str, Dict[str, Any]] = {
    "relaxed": {"PROMPT_INJECTION_BLOCK_THRESHOLD": 0.95, "PROMPT_INJECTION_SANITIZE_THRESHOLD": 0.80},
    "balanced": {"PROMPT_INJECTION_BLOCK_THRESHOLD": 0.85, "PROMPT_INJECTION_SANITIZE_THRESHOLD": 0.60},
    "strict": {"PROMPT_INJECTION_BLOCK_THRESHOLD": 0.70, "PROMPT_INJECTION_SANITIZE_THRESHOLD": 0.40},
}

_KEYS = [
    "PROMPT_INJECTION_BLOCK_THRESHOLD", "PROMPT_INJECTION_SANITIZE_THRESHOLD",
    "SEMANTIC_CACHE_SIMILARITY_THRESHOLD", "PII_ACTION",
    "PII_ENABLED", "INJECTION_ENABLED", "JAILBREAK_ENABLED",
    "RATE_LIMIT_PER_MINUTE",
]


def snapshot() -> Dict[str, Any]:
    return {k: getattr(settings, k) for k in _KEYS}


def apply(values: Dict[str, Any], persist: bool = True) -> Dict[str, Any]:
    for k, v in values.items():
        if k in _KEYS:
            setattr(settings, k, v)
    if persist:
        try:
            with open(PATH, "w") as f:
                json.dump(snapshot(), f, indent=2)
        except Exception as e:
            logger.warning(f"Could not persist runtime settings: {e}")
    return snapshot()


def load() -> None:
    try:
        if os.path.exists(PATH):
            with open(PATH) as f:
                apply(json.load(f), persist=False)
    except Exception as e:
        logger.warning(f"Could not load runtime settings: {e}")

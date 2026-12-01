"""
Semantic cache.

Lookup order: exact match (normalized prompt hash) then cosine similarity over prompt
embeddings, using SEMANTIC_CACHE_SIMILARITY_THRESHOLD. Entries are scoped per tenant
(user id, else "anon") so one user never receives another user's cached answer, and have a
TTL and a size cap.

Embedder: SEMANTIC_CACHE_EMBEDDER=hashing (default, dependency-free character n-gram hashing,
catches rewordings and small edits but is NOT a neural sentence embedding) or minilm
(sentence-transformers all-MiniLM-L6-v2, used only if installed and its weights are available).
"""
import re
import time
import math
import hashlib
import logging
from typing import Optional, Dict, Any, List, Tuple

from ..core.config import settings

logger = logging.getLogger("sentra.cache")

DIM = 512


def _norm(prompt: str) -> str:
    return re.sub(r"\s+", " ", prompt.strip().lower())


def _hash_embed(text: str) -> List[float]:
    cleaned = re.sub(r"[^\w\s]", "", _norm(text))
    t = "  " + cleaned + "  "
    vec = [0.0] * DIM
    grams = [t[i:i + 3] for i in range(len(t) - 2)]
    words = t.split()
    for g in grams + words:
        h = int(hashlib.md5(g.encode("utf-8")).hexdigest()[:8], 16)
        vec[h % DIM] += 1.0 if (h >> 31) & 1 else -1.0
        vec[(h >> 9) % DIM] += 0.5
    n = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / n for v in vec]


class SemanticCache:
    def __init__(self):
        self._store: Dict[str, Dict[str, Any]] = {}  # key = tenant:hash
        self._minilm = None
        self._minilm_failed = False

    # ---- embedding ----
    def _embed(self, text: str) -> List[float]:
        if getattr(settings, "SEMANTIC_CACHE_EMBEDDER", "hashing") == "minilm" and not self._minilm_failed:
            try:
                if self._minilm is None:
                    from sentence_transformers import SentenceTransformer
                    self._minilm = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2")
                return [float(x) for x in self._minilm.encode(_norm(text), normalize_embeddings=True)]
            except Exception as e:
                logger.warning(f"MiniLM embedder unavailable, using hashing embedder: {e}")
                self._minilm_failed = True
        return _hash_embed(text)

    @property
    def embedder_name(self) -> str:
        if getattr(settings, "SEMANTIC_CACHE_EMBEDDER", "hashing") == "minilm" and not self._minilm_failed:
            return "minilm"
        return "hashing"

    def _evict(self):
        now = time.time()
        ttl = settings.CACHE_TTL_SECONDS
        for k in [k for k, v in self._store.items() if now - v["cached_at"] > ttl]:
            del self._store[k]
        while len(self._store) > settings.CACHE_MAX_ENTRIES:
            oldest = min(self._store, key=lambda k: self._store[k]["cached_at"])
            del self._store[oldest]

    # ---- API ----
    async def lookup(self, prompt: str, tenant: str = "anon") -> Optional[Dict[str, Any]]:
        now = time.time()
        ttl = settings.CACHE_TTL_SECONDS
        key = f"{tenant}:{hashlib.sha256(_norm(prompt).encode()).hexdigest()}"
        hit = self._store.get(key)
        if hit and now - hit["cached_at"] <= ttl:
            return {**hit, "match": "exact", "similarity": 1.0}
        threshold = float(settings.SEMANTIC_CACHE_SIMILARITY_THRESHOLD)
        entries = [(k, v) for k, v in self._store.items() if v["tenant"] == tenant and now - v["cached_at"] <= ttl]
        if not entries:
            return None
        q = self._embed(prompt)
        best: Tuple[float, Optional[Dict[str, Any]]] = (0.0, None)
        for _, v in entries:
            sim = sum(a * b for a, b in zip(q, v["embedding"]))
            if sim > best[0]:
                best = (sim, v)
        if best[1] is not None and best[0] >= threshold:
            return {**best[1], "match": "semantic", "similarity": round(best[0], 4)}
        return None

    async def store(self, prompt: str, response: str, model: str, tokens: Dict[str, int], tenant: str = "anon"):
        key = f"{tenant}:{hashlib.sha256(_norm(prompt).encode()).hexdigest()}"
        self._store[key] = {
            "tenant": tenant,
            "response": response,
            "model": model,
            "tokens": tokens,
            "cached_at": time.time(),
            "embedding": self._embed(prompt),
        }
        self._evict()

    def clear(self):
        self._store.clear()


semantic_cache = SemanticCache()

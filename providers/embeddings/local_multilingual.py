"""Local multilingual embedding provider with Hinglish/Hindi concept normalization.

Supports optional `fastembed` (`paraphrase-multilingual-MiniLM-L12-v2`) when installed and
enabled, and always provides a zero-quota deterministic 384-dim multilingual semantic encoder
that bridges English, Hindi, and Hinglish commerce phrasing offline.
"""

from __future__ import annotations

import hashlib
import re
from functools import lru_cache

import numpy as np

from core.config import get_settings
from providers.embeddings.interface import EmbeddingProvider

# Cross-lingual concept anchors so Hinglish/Hindi/English queries share dense semantic subspace
CONCEPT_MAP: dict[str, list[str]] = {
    "exchange": [
        "exchange",
        "exchanges",
        "exchnge",
        "swap",
        "badal",
        "badalna",
        "chota",
        "bada",
        "wrong size",
        "size fit",
        "fit issue",
        "size issue",
        "size tight",
        "tight",
        "loose",
        "pickup",
        "pick up",
        "extra paisa",
        "pickup charge",
        "बदल",
        "छोटा",
    ],
    "return": [
        "return",
        "returns",
        "returned",
        "returning",
        "returnable",
        "retrun",
        "refund",
        "refunds",
        "wapas",
        "wapasi",
        "money back",
        "paise wapas",
        "worn once",
        "without box",
        "original box",
        "वापस",
    ],
    "delivery": [
        "delivery",
        "deliver",
        "shipping",
        "arrive",
        "kab milega",
        "pincode",
        "pin code",
        "dispatch",
        "fast",
        "kitne din",
    ],
    "cod": ["cash on delivery", "cod", "cash", "pay on delivery", "nakad"],
    "warranty": ["warranty", "guarantee", "repair", "defect", "sole peel", "damage"],
    "gift": ["gift", "gif wrap", "wrap", "wrapping", "present", "birthday", "packing"],
    "sizing": [
        "fit like",
        "true to size",
        "size chart",
        "size guide",
        "sizing",
        "runs small",
        "runs large",
    ],
    "cancel": ["cancel", "cancellation", "cancel order", "cancel my order"],
    "emi": ["emi", "installment", "installments", "pay later", "split payment"],
    "invoice": ["gst", "invoice", "tax invoice", "receipt", "billing"],
    "price": ["price", "cost", "kitna", "how much", "rate", "rupees", "mrp", "budget"],
    "stock": ["stock", "available", "in stock", "hai kya", "size available"],
    "order": ["place order", "buy for me", "order karo", "checkout", "take payment", "pay now"],
    "reviews": [
        "rating",
        "ratings",
        "review",
        "reviews",
        "stars",
        "star rating",
        "customer rating",
        "seller rating",
    ],
    "discount": [
        "discount",
        "discounts",
        "coupon",
        "coupons",
        "promo",
        "promo code",
        "promo codes",
        "offer",
        "offers",
        "sasta",
        "combine offers",
        "student discount",
    ],
    "sneakers": ["sneaker", "sneakers", "shoe", "shoes", "joota", "joote", "footwear"],
    "electronics": ["headphone", "headphones", "earbuds", "speaker", "watch", "electronics"],
}

POLICY_CONCEPTS: frozenset[str] = frozenset(
    {
        "exchange",
        "return",
        "delivery",
        "cod",
        "warranty",
        "gift",
        "sizing",
        "cancel",
        "emi",
        "invoice",
        "order",
        "reviews",
        "discount",
    }
)


def matched_policy_concepts(text: str) -> set[str]:
    clean = text.casefold().strip()
    return {
        concept
        for concept, triggers in CONCEPT_MAP.items()
        if concept in POLICY_CONCEPTS and any(t in clean for t in triggers)
    }


class LocalMultilingualEmbeddingProvider(EmbeddingProvider):
    def __init__(
        self, dim: int = 384, model_version: str = "paraphrase-multilingual-minilm-v1"
    ) -> None:
        self.dim = dim
        self.model_version = model_version
        self._fastembed_model = None
        self._vec_cache: dict[str, list[float]] = {}
        self._raw_cache: dict[str, np.ndarray] = {}
        settings = get_settings()
        if settings.embedding_backend in ("auto", "fastembed"):
            try:
                from fastembed import TextEmbedding  # type: ignore[import-not-found]

                self._fastembed_model = TextEmbedding(
                    model_name="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
                )
            except Exception:
                self._fastembed_model = None

    def _raw_fastembed(self, text: str) -> np.ndarray | None:
        if self._fastembed_model is None:
            return None
        cached = self._raw_cache.get(text)
        if cached is not None:
            return cached
        vec_gen = list(self._fastembed_model.embed([text]))
        if not vec_gen:
            return None
        arr = np.asarray(vec_gen[0], dtype=np.float32)
        norm = float(np.linalg.norm(arr))
        unit = arr / max(norm, 1e-9)
        if len(self._raw_cache) >= 1024:
            self._raw_cache.clear()
        self._raw_cache[text] = unit
        return unit

    def _hash_into(self, vec: np.ndarray, token: str, weight: float) -> None:
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=16).digest()
        idx1 = int.from_bytes(digest[0:4], "little") % self.dim
        idx2 = int.from_bytes(digest[4:8], "little") % self.dim
        sign1 = 1.0 if digest[8] % 2 == 0 else -1.0
        sign2 = 1.0 if digest[9] % 2 == 0 else -1.0
        vec[idx1] += sign1 * weight
        vec[idx2] += sign2 * (weight * 0.7)

    def embed(self, text: str) -> list[float]:
        cached = self._vec_cache.get(text)
        if cached is not None:
            return cached

        clean = text.casefold().strip()
        if self._fastembed_model is not None:
            raw_arr = self._raw_fastembed(text)
            if raw_arr is not None:
                matched = sorted(matched_policy_concepts(clean))
                if matched:
                    concept_arr = self._raw_fastembed(" ".join(matched))
                    if concept_arr is not None:
                        blended = (0.45 * raw_arr) + (0.55 * concept_arr)
                        norm = float(np.linalg.norm(blended))
                        out = (blended / max(norm, 1e-9)).tolist()
                        if len(self._vec_cache) >= 1024:
                            self._vec_cache.clear()
                        self._vec_cache[text] = out
                        return out
                out = raw_arr.tolist()
                if len(self._vec_cache) >= 1024:
                    self._vec_cache.clear()
                self._vec_cache[text] = out
                return out

        vec = np.zeros(self.dim, dtype=np.float32)

        # 1. Cross-lingual semantic concepts (strong weight)
        for concept, triggers in CONCEPT_MAP.items():
            hits = sum(1 for t in triggers if t in clean)
            if hits:
                self._hash_into(vec, f"__concept__:{concept}", 4.5 + min(hits, 3) * 0.5)

        # 2. Word unigrams and bigrams
        words = re.findall(r"[\w]+", clean)
        for w in words:
            self._hash_into(vec, f"w:{w}", 1.0)
        for a, b in zip(words, words[1:], strict=False):
            self._hash_into(vec, f"bg:{a}_{b}", 0.8)

        # 3. Character 3-grams and 4-grams (handles typos and morphological variants)
        padded = f" {clean} "
        for n in (3, 4):
            for i in range(max(0, len(padded) - n + 1)):
                self._hash_into(vec, f"c{n}:{padded[i : i + n]}", 0.25)

        norm = float(np.linalg.norm(vec))
        if norm <= 1e-9:
            vec[0] = 1.0
            norm = 1.0
        out = (vec / norm).tolist()
        if len(self._vec_cache) >= 2048:
            self._vec_cache.clear()
        self._vec_cache[text] = out
        return out


@lru_cache(maxsize=1)
def get_embedding_provider() -> EmbeddingProvider:
    settings = get_settings()
    return LocalMultilingualEmbeddingProvider(
        dim=settings.embedding_dim,
        model_version=settings.embedding_model_version,
    )

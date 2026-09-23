"""Fast, dependency-free product ranking for SuperPOS live search fields."""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any


class SmartSearchEngine:
    """Rank cached product rows with predictable, Google-like relevance rules."""

    def __init__(self, products: list[Any] | None = None):
        self.cached_products: list[Any] = list(products or [])

    def set_products(self, products: list[Any] | None) -> None:
        self.cached_products = list(products or [])

    @staticmethod
    def _field(product: Any, name: str) -> str:
        try:
            value = product.get(name, "") if isinstance(product, dict) else product[name]
        except (KeyError, IndexError, TypeError):
            value = ""
        return str(value or "")

    @staticmethod
    def _compact(value: str) -> str:
        return re.sub(r"[^a-z0-9]", "", value.lower())

    @classmethod
    def _tokens(cls, value: str) -> list[str]:
        # Keep ordinal labels together so ``Urdu 9th`` has the U9 acronym.
        return re.findall(r"[a-z]+|\d+[a-z]*", value.lower())

    @classmethod
    def _acronym(cls, name: str) -> str:
        return "".join(token[0] for token in cls._tokens(name) if token)

    def score(self, product: Any, query: str) -> int:
        """Return the highest applicable score for a cached product row."""
        query = str(query or "").strip().lower()
        if not query:
            return 0
        name = self._field(product, "name").strip()
        barcode = self._field(product, "barcode").strip()
        sku = self._field(product, "sku").strip()
        normalized_query = self._compact(query)
        normalized_name = self._compact(name)
        query_tokens = self._tokens(query)
        name_tokens = self._tokens(name)

        if normalized_query and normalized_query in {self._compact(barcode), self._compact(sku)}:
            return 100
        if name.lower().startswith(query):
            return 90
        if normalized_query and normalized_query == self._acronym(name):
            return 80
        # Acronyms may include typed spacing ("U 9") and product names may have
        # joined alphanumeric labels ("Urdu 9th").
        if normalized_query and normalized_query == self._compact(self._acronym(name)):
            return 80
        if len(query_tokens) > 1 and all(
            any(name_token.startswith(token) for name_token in name_tokens)
            for token in query_tokens
        ):
            return 70
        if normalized_query and normalized_query in normalized_name:
            return 60

        # Fuzzy matching is intentionally last and bounded to 40..59 so it never
        # outranks a real textual match.
        candidates = [normalized_name, *name_tokens]
        ratio = max((SequenceMatcher(None, normalized_query, candidate).ratio() for candidate in candidates if candidate), default=0.0)
        if ratio >= 0.62:
            return min(59, max(40, int(ratio * 60)))
        return 0

    def search(self, query: str, limit: int | None = None) -> list[Any]:
        """Return cached products ranked by relevance; empty queries preserve cache order."""
        if not str(query or "").strip():
            results = list(self.cached_products)
        else:
            scored = [(self.score(product, query), product) for product in self.cached_products]
            scored = [entry for entry in scored if entry[0] >= 40]
            scored.sort(key=lambda entry: (-entry[0], self._field(entry[1], "name").lower()))
            results = [product for _, product in scored]
        return results[:limit] if limit else results

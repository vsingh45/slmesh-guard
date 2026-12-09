"""Reversible masking.

Everything sent to SLMesh and everything written to the event log is masked. A Vault lives
for one proxied request, so tokens put into the upstream request can be restored in the
model's answer. Secrets are never restored.
"""
from __future__ import annotations

import json
import re
from typing import Any

from .models import Span

_PATTERNS: list[tuple[str, str]] = [
    ("SECRET", r"sk[-_](?:live|test|proj)[-_][A-Za-z0-9_\-]{8,}|AKIA[0-9A-Z]{16}|ghp_[A-Za-z0-9]{20,}|xox[bp]-[A-Za-z0-9-]{10,}"
               r"|-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
    ("EMAIL", r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    ("CARD", r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)"),
    ("PHONE", r"(?<![\w])(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?![\w])"),
]
TOKEN_RE = re.compile(r"⟦([A-Z]+)_(\d+)⟧")
NEVER_RESTORE = {"SECRET"}


def _luhn_ok(digits: str) -> bool:
    nums = [int(c) for c in digits if c.isdigit()]
    if not 13 <= len(nums) <= 19:
        return False
    total = 0
    for i, n in enumerate(reversed(nums)):
        if i % 2:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


class Vault:
    def __init__(self) -> None:
        self._by_token: dict[str, str] = {}
        self._by_value: dict[str, str] = {}
        self._counts: dict[str, int] = {}

    def _token(self, kind: str, value: str) -> str:
        if value in self._by_value:
            return self._by_value[value]
        self._counts[kind] = self._counts.get(kind, 0) + 1
        tok = f"⟦{kind}_{self._counts[kind]}⟧"
        self._by_token[tok] = value
        self._by_value[value] = tok
        return tok

    def mask(self, text: str) -> str:
        for kind, pat in _PATTERNS:
            def repl(m: re.Match, kind: str = kind) -> str:
                if kind == "CARD" and not _luhn_ok(m.group(0)):
                    return m.group(0)
                return self._token(kind, m.group(0))
            text = re.sub(pat, repl, text)
        return text

    def mask_obj(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return self.mask(obj)
        if isinstance(obj, dict):
            return {k: self.mask_obj(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.mask_obj(v) for v in obj]
        return obj

    def apply_spans(self, masked: str, spans: list[Span], strip_kinds: set[str]) -> str:
        """Strip risky spans (e.g. injected text) and mask names reported by SLMesh.

        Spans index into the masked text. Overlapping spans are merged; later ones are
        applied first so earlier offsets stay valid.
        """
        chosen = sorted((s for s in spans if s.kind in strip_kinds or s.kind == "name"), key=lambda s: s.start)
        merged: list[Span] = []
        for s in chosen:
            if merged and s.start <= merged[-1].end:
                last = merged[-1]
                kind = "injection" if "injection" in (last.kind, s.kind) else last.kind
                merged[-1] = Span(start=last.start, end=max(last.end, s.end), kind=kind)
            else:
                merged.append(s)
        out = masked
        for s in reversed(merged):
            start, end = max(0, s.start), min(len(out), s.end)
            if s.kind == "name":
                rep = self._token("NAME", out[start:end])
            else:
                rep = "[removed by guard]"
            out = out[:start] + rep + out[end:]
        return out

    def unmask(self, text: str, keep_masked: set[str] | None = None) -> str:
        keep = NEVER_RESTORE | (keep_masked or set())

        def repl(m: re.Match) -> str:
            if m.group(1) in keep:
                return m.group(0)
            return self._by_token.get(m.group(0), m.group(0))
        return TOKEN_RE.sub(repl, text)

    def unmask_obj(self, obj: Any, keep_masked: set[str] | None = None) -> Any:
        if isinstance(obj, str):
            return self.unmask(obj, keep_masked)
        if isinstance(obj, dict):
            return {k: self.unmask_obj(v, keep_masked) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.unmask_obj(v, keep_masked) for v in obj]
        return obj


def excerpt(masked_text: str, limit: int = 280) -> str:
    """Short, already-masked text for the event log."""
    t = " ".join(masked_text.split())
    return t if len(t) <= limit else t[: limit - 1] + "…"


def args_to_text(name: str, arguments: dict) -> str:
    return f"{name}({json.dumps(arguments, ensure_ascii=False, sort_keys=True)})"

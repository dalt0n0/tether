"""Tether Auto (not a provider's own "auto" model, such as Hatz's): an admin pairs a fast model with a strong one, and each step of a turn uses whichever fits.

- A turn starts on the strong model when the request looks like diagnosis or change work (or is long, or brings
  documents), otherwise on the fast one.
- The strong model takes over for the rest of the turn when a command fails or is denied, after many steps, and
  before any change: if the fast model proposes one, its reply is set aside and the strong model makes that step.
- If a call fails, the other model gets one try.
"""
from __future__ import annotations

import re

AUTO = "tether:auto"
ESCALATE_AFTER_STEPS = 8

_STRONG = re.compile(
    r"\b(fix|repair|resolve|change|configure|set ?up|install|uninstall|remove|delete|disable|enable|migrate|"
    r"upgrade|update|patch|restore|roll ?back|reboot|restart|script|automate|plan|design|root cause|why|"
    r"investigate|troubleshoot|diagnose|broken|fail(s|ed|ing|ure)?|error|crash(es|ed|ing)?|slow|down|outage|"
    r"compare|review|audit|security|compromis\w*|malware|ransomware)\b", re.IGNORECASE)


def is_auto(conv: dict) -> bool:
    return conv.get("model") == AUTO


def config(get) -> dict | None:
    """The admin's pair, or None if Auto isn't set up. get is cfg()."""
    c = get("auto_models") or {}
    pair = {t: c.get(t) for t in ("fast", "strong")}
    if all(isinstance(v, dict) and isinstance(v.get("model"), str) and v["model"] and isinstance(v.get("connection_id"), int)
           for v in pair.values()):
        return pair
    return None


def first_tier(text: str, files: list[dict]) -> str:
    if len(text) > 500 or any(f.get("kind") in ("pdf", "document") for f in files) or _STRONG.search(text or ""):
        return "strong"
    return "fast"


def other(tier: str) -> str:
    return "fast" if tier == "strong" else "strong"

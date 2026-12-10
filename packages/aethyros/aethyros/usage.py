"""Provider usage in one shape (Phase 8.07).

The bounded route reports {"inputTokens", "outputTokens", "reasoningTokens", "cacheReadInputTokens", "totalTokens"};
the native session route reports {"input", "output", "reasoning", "cache": {"read", "write"}}. Every reader used to
sum "input"/"output" only, so bounded-route usage was counted as 0. normalize() maps both (and its own output) to:
{"input", "output", "reasoning", "cache_read", "cache_write", "total"}; None when nothing was reported."""

KEYS = ("input", "output", "reasoning", "cache_read", "cache_write", "total")


def _int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def normalize(usage):
    if not isinstance(usage, dict):
        return None
    cache = usage.get("cache") if isinstance(usage.get("cache"), dict) else {}
    out = {
        "input": _int(usage.get("input", usage.get("inputTokens"))),
        "output": _int(usage.get("output", usage.get("outputTokens"))),
        "reasoning": _int(usage.get("reasoning", usage.get("reasoningTokens"))),
        "cache_read": _int(usage.get("cache_read", cache.get("read", usage.get("cacheReadInputTokens")))),
        "cache_write": _int(usage.get("cache_write", cache.get("write", usage.get("cacheWriteInputTokens")))),
    }
    reported_total = _int(usage.get("total", usage.get("totalTokens")))
    known = [out["input"], out["output"]]
    out["total"] = reported_total if reported_total is not None else (sum(v for v in known if v is not None)
                                                                      if any(v is not None for v in known) else None)
    return out if any(v is not None for v in out.values()) else None


def tokens(usage, key):
    """One normalized field, 0 when absent (for sums over calls that did report usage)."""
    normalized = normalize(usage)
    return (normalized or {}).get(key) or 0

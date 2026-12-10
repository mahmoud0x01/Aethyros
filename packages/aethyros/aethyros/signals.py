"""The signal layer: plain code that watches Y's steps and decides whether X is needed, and with which
lens. It costs no model calls; most steps raise no signal.

A step record (built by worker.py) is a dict:
  {"n", "action", "input", "ok", "result", "refs_known", "claims": [{"statement", "basis", "refs"}], "computed": [float]}
"""
import re

NUMBER = re.compile(r"-?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?")
BUDGET_SHARE = 0.6


def numbers(text):
    out = []
    for raw in NUMBER.findall(text or ""):
        if any(c.isdigit() for c in raw):
            try:
                out.append(float(raw.replace(",", "")))
            except ValueError:
                pass
    return out


def close(a, b):
    return abs(a - b) <= max(0.01, 0.0005 * abs(b)) or any(abs(a - b * k) <= max(0.01, 0.0005 * abs(b * k)) for k in (100, 0.01))


def unknown_refs(step, known):
    """Claims that cite ids Aethyros never produced (fabricated citations): deterministic, no model needed."""
    return sorted({ref for claim in step.get("claims", []) for ref in claim.get("refs", []) if ref not in known})


def contradiction(step, computed):
    """A computed claim whose numbers do not include any computed result it cites."""
    for claim in step.get("claims", []):
        if claim.get("basis") != "computed":
            continue
        cited = [computed[r] for r in claim.get("refs", []) if r in computed]
        stated = numbers(claim.get("statement"))
        if cited and stated and not any(close(s, c) for s in stated for c in cited):
            return claim["statement"]
    return None


def detect(steps, *, known, computed, used, allowance, fired):
    """Lenses to wake after the latest step, each with a reason. `fired` holds one-shot lenses already used."""
    if not steps:
        return []
    last, out = steps[-1], []
    previous = steps[-2] if len(steps) > 1 else None
    if previous and previous["action"] == last["action"] and previous["input"] == last["input"] and last["action"] != "answer":
        out.append(("stuck", f"step {last['n']} repeats step {previous['n']} exactly"))
    elif previous and not previous["ok"] and not last["ok"] and previous["action"] == last["action"]:
        out.append(("stuck", f"two failed {last['action']} steps in a row"))
    elif sum(s["action"] == "search" for s in steps) >= 3 and not any(s["action"] == "answer" for s in steps):
        if "searching" not in fired:
            fired.add("searching")
            out.append(("stuck", "three searches without an answer"))
    if said := contradiction(last, computed):
        out.append(("epistemic", f"a computed claim does not match the computation it cites: {said[:160]}"))
    if used >= BUDGET_SHARE * allowance and "budget" not in fired and last["action"] != "answer":
        fired.add("budget")
        out.append(("budget", f"{used} of {allowance} calls used without an answer"))
    return out

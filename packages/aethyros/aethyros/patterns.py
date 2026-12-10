"""Pattern memory (duo-v2): earlier problems with their causes and fixes, kept across tasks.

Aethyros adds a pattern when its brain diagnosed a failure, or when the worker fixed a failure Aethyros was still
investigating (the diagnosis and the fix are kept together). The worker can search and add patterns itself through the
Aethyros MCP server (mcp_server.py), without asking Aethyros's brain.
"""
import hashlib
import re

WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{3,}")
STOP = {"error", "errors", "failed", "line", "file", "with", "from", "that", "this", "none", "true", "false", "most",
        "recent", "call", "last", "traceback", "bash", "self"}


def key(signature):
    normalized = re.sub(r"\d+", "#", signature.lower())
    normalized = re.sub(r"0x[0-9a-f]+|/[\w./-]+", "~", normalized)
    return hashlib.sha256(normalized.encode()).hexdigest()


def words(text, limit=10):
    seen = []
    for w in WORD.findall(text or ""):
        w = w.lower().strip(".")
        if w not in STOP and w not in seen:
            seen.append(w)
    return seen[:limit]


class PatternMemory:
    def __init__(self, store):
        self.store = store

    def add(self, signature, cause, fix, objective="", source="aethyros"):
        with self.store.connect() as db:
            row = db.execute("""INSERT INTO aethyros_patterns(signature_hash, signature, cause, fix, objective, source)
                                VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
                             (key(signature), signature[:600], (cause or "")[:1000], (fix or "")[:1000], (objective or "")[:300],
                              source)).fetchone()
            return row["id"]

    def search(self, text, limit=3):
        """Exact match on the normalized signature first, then full-text similarity on its distinctive words."""
        with self.store.connect() as db:
            rows = db.execute("""SELECT id, signature, cause, fix, objective, source, uses, created_at::text AS created_at
                                 FROM aethyros_patterns WHERE signature_hash=%s ORDER BY created_at DESC LIMIT %s""",
                              (key(text), limit)).fetchall()
            terms = words(text)
            if len(rows) < limit and terms:
                query = " | ".join(re.sub(r"[^a-z0-9_]", "", t) for t in terms if re.sub(r"[^a-z0-9_]", "", t))
                if query:
                    more = db.execute("""SELECT id, signature, cause, fix, objective, source, uses, created_at::text AS created_at,
                                         ts_rank(to_tsvector('simple', signature || ' ' || cause || ' ' || fix),
                                                 to_tsquery('simple', %s)) AS rank
                                         FROM aethyros_patterns
                                         WHERE to_tsvector('simple', signature || ' ' || cause || ' ' || fix) @@ to_tsquery('simple', %s)
                                         ORDER BY rank DESC, created_at DESC LIMIT %s""", (query, query, limit * 3)).fetchall()
                    known = {r["id"] for r in rows}
                    # Two or more shared distinctive words, so one common word does not match everything.
                    for r in more:
                        shared = len(set(words(r["signature"] + " " + r["cause"], 40)) & set(terms))
                        if r["id"] not in known and shared >= 2:
                            rows.append({k: v for k, v in r.items() if k != "rank"})
                        if len(rows) >= limit:
                            break
            if rows:
                db.execute("UPDATE aethyros_patterns SET uses = uses + 1 WHERE id = ANY(%s)", ([r["id"] for r in rows],))
            return [dict(r) for r in rows[:limit]]

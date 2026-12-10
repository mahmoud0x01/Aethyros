"""Phase 6 · Permissioned memory (see docs/AETHYROS_PHASE6_PLAN.md).

Rules this module enforces:
- Off unless enabled. Recording and retrieval are separate switches per workspace and per task.
- Nothing unverified becomes a fact. An episode records what happened; only a claim that is record-backed,
  still supported by live, hash-matching evidence, and passed by a verifier or a named human is promoted.
- Minimized: an episode keeps digests, strategy, gates, costs and evidence pointers, not text, unless opted in.
- Filter before rank: principal, workspace, status and expiry are applied in SQL before any ranking or count.
- Deletion removes content and leaves a tombstone; derived records go with it.
"""
import hashlib
import json
import math
import os
import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from psycopg.types.json import Jsonb

from . import usage as usage_shape

DEFAULT_SETTINGS = {
    "episodic": {"record": False, "retrieve": False},
    "semantic": {"record": False, "retrieve": False},
    "retention_days": 90,
    "store_text": False,
    # text: full-text with a term-coverage threshold (the default). vector: exact cosine over local embeddings.
    # hybrid: either match counts, ranked by their mean.
    "retrieval": "text",
}
RETRIEVAL_MODES = ("text", "vector", "hybrid")
# 6.06: a local, deterministic embedding; no memory text leaves the machine. Hashed word and character-trigram
# features, signed, L2-normalized. Its identity is stored with every vector, so a model change is detectable.
EMBEDDING = {"model": "hash-ngram-v1", "dims": 256, "distance": "cosine"}
# Chosen on the dev recall fixture (qa/retrieval_recall.py, docs/parity/phase6/retrieval-recall.json), never on holdout
# tasks: the highest-recall threshold whose precision stays within 0.02 of text retrieval (0.35: recall@5 0.855, precision
# 0.896, against text 0.766 and 0.912).
MIN_SIMILARITY = 0.35
# Classifications that assert something about a record; only these can become facts. "observed" is what the direct
# and operation routes use for a statement read straight from a cited record, so it counts as record-backed too.
PROMOTABLE = {"observed", "supported"}
REDACTED = "[deleted memory]"
RETRIEVE_LIMIT = 5
RETRIEVE_CHARS = 4000
# A fact is relevant only when it contains at least this share of the objective's meaningful terms.
MIN_COVERAGE = 0.5
WORDS = re.compile(r"[A-Za-z0-9]{3,}")
# Words that carry no topic; matching on them alone would retrieve unrelated facts.
STOPWORDS = frozenset("""
about after again all also and any are because been before being between both but can could did does doing done
during each few for from further get got had has have having her here hers him his how into its itself just let
may might more most must not now off once only other our ours out over own same she should some such than that
the their theirs them then there these they this those through too under until very was were what when where which
while who whom why will with would you your yours went gone goes going yes per via
""".split())


def _workspace(db):
    row = db.execute("SELECT directory FROM aethyros_workspace").fetchone()
    return row["directory"] if row else ""


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def merge_settings(current, changes):
    """Apply a partial update; unknown keys and wrong types are refused (ValueError)."""
    merged = json.loads(json.dumps(current))
    for key, value in changes.items():
        if key in ("episodic", "semantic"):
            if not isinstance(value, dict) or set(value) - {"record", "retrieve"} or \
                    not all(isinstance(v, bool) for v in value.values()):
                raise ValueError(f"{key} takes record and retrieve booleans")
            merged[key].update(value)
        elif key == "retention_days":
            if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 3650:
                raise ValueError("retention_days must be 1-3650")
            merged[key] = value
        elif key == "store_text":
            if not isinstance(value, bool):
                raise ValueError("store_text must be a boolean")
            merged[key] = value
        elif key == "retrieval":
            if value not in RETRIEVAL_MODES:
                raise ValueError("retrieval must be text, vector or hybrid")
            merged[key] = value
        else:
            raise ValueError(f"unknown memory setting {key}")
    return merged


def settings(db):
    row = db.execute("SELECT settings FROM aethyros_memory_settings WHERE workspace=%s", (_workspace(db),)).fetchone()
    return merge_settings(DEFAULT_SETTINGS, row["settings"]) if row else json.loads(json.dumps(DEFAULT_SETTINGS))


def save_settings(db, changes):
    merged = merge_settings(settings(db), changes)
    db.execute("""INSERT INTO aethyros_memory_settings(workspace, settings) VALUES(%s,%s)
                  ON CONFLICT(workspace) DO UPDATE SET settings=EXCLUDED.settings, updated_at=now()""",
               (_workspace(db), Jsonb(merged)))
    return merged


def wanted(db, task_input, kind, action):
    """A task records or retrieves only when both the task and the workspace allow it."""
    use = (task_input or {}).get("memory") or {}
    return bool(use.get(action)) and bool(settings(db)[kind][action])


def _event(db, task_id, kind, detail):
    db.execute("INSERT INTO aethyros_events(task_id,kind,detail) VALUES(%s,%s,%s)", (task_id, kind, Jsonb(detail)))


# ---- 6.02 episodic -------------------------------------------------------------------------------------------

def record_episode(db, task_id):
    """One minimized episode per terminal task, in the same transaction as the terminal state (idempotent)."""
    task = db.execute("SELECT id, principal, status, input, result FROM aethyros_tasks WHERE id=%s", (task_id,)).fetchone()
    if task is None or not wanted(db, task["input"], "episodic", "record"):
        return None
    conf = settings(db)
    events = db.execute("SELECT kind, detail FROM aethyros_events WHERE task_id=%s ORDER BY seq", (task_id,)).fetchall()
    planned = next((e["detail"] for e in events if e["kind"] == "PLANNING" and "nodes" in e["detail"]), {})
    classified = next((e["detail"] for e in events if e["kind"] == "CLASSIFYING"), {})
    settled = [e["detail"] for e in events if e["kind"] == "dispatch.settled"]
    usage = [s.get("usage") or {} for s in settled]
    evidence = db.execute("SELECT source_id, content_sha256, evidence_type FROM aethyros_evidence WHERE task_id=%s ORDER BY source_id",
                          (task_id,)).fetchall()
    inp, result = task["input"], task["result"] or {}
    content = {
        "objective_sha256": _sha(inp["objective"]),
        "strategy": inp.get("strategy"), "mode": (inp.get("execution") or {}).get("mode"),
        "policy": classified.get("policy"), "profile": classified.get("profile"),
        "operations": [n.get("name") for n in planned.get("nodes", [])],
        "gates": [e["detail"].get("decision") for e in events if e["kind"] == "gate.decided"],
        "outcome": task["status"],
        "error_type": next((e["detail"].get("error_type") for e in reversed(events) if e["kind"] == task["status"]), None),
        "dispatches": len(settled),
        "input_tokens": sum(usage_shape.tokens(u, "input") for u in usage),
        "output_tokens": sum(usage_shape.tokens(u, "output") for u in usage),
        "findings": len(result.get("findings", [])),
        "model": inp.get("model"),
    }
    if conf["store_text"]:
        content["objective"] = inp["objective"]
    refs = [{"source_id": e["source_id"], "sha256": e["content_sha256"], "type": e["evidence_type"]} for e in evidence]
    memory_id = "mem_" + uuid4().hex
    expires = datetime.now(timezone.utc) + timedelta(days=conf["retention_days"])
    inserted = db.execute("""INSERT INTO aethyros_memories(id, kind, principal, workspace, source_task, source_refs, content,
                                                        search, expires_at)
                             VALUES(%s,'episodic',%s,%s,%s,%s,%s,NULL,%s)
                             ON CONFLICT DO NOTHING RETURNING id""",
                          (memory_id, task["principal"], _workspace(db), task_id, Jsonb(refs), Jsonb(content), expires)).fetchone()
    if inserted:
        _event(db, task_id, "memory.recorded", {"memory_id": memory_id, "kind": "episodic"})
    return inserted["id"] if inserted else None


# ---- 6.03 semantic -------------------------------------------------------------------------------------------

def promote(db, principal, task_id, ordinal, validation):
    """Promote one claim to a semantic record, or refuse with a typed reason. Every decision is recorded."""
    def refuse(reason, **extra):
        db.execute("""INSERT INTO aethyros_memory_validations(principal, source_task, claim_ordinal, decision, detail)
                      VALUES(%s,%s,%s,'refused',%s)""", (principal, task_id, ordinal, Jsonb({"reason": reason, **extra})))
        return {"refused": reason, **extra}

    task = db.execute("SELECT principal, status, input FROM aethyros_tasks WHERE id=%s", (task_id,)).fetchone()
    if task is None or task["principal"] != principal:
        return {"not_found": True}
    if not settings(db)["semantic"]["record"]:
        return refuse("semantic_recording_disabled")
    if not ((task["input"] or {}).get("memory") or {}).get("record"):
        # Both switches: the workspace allows recording and the task asked for it.
        return refuse("task_recording_disabled")
    if task["status"] != "COMPLETED":
        return refuse("task_not_completed")
    claim = db.execute("SELECT statement, classification FROM aethyros_claims WHERE task_id=%s AND ordinal=%s",
                       (task_id, ordinal)).fetchone()
    if claim is None:
        return refuse("unknown_claim")
    if claim["classification"] not in PROMOTABLE:
        return refuse("not_record_backed", classification=claim["classification"])
    links = db.execute("""SELECT l.source_id, l.relation, l.evidence_sha256, e.summary, e.withdrawn_at, e.evidence_type,
                                 encode(sha256(convert_to(e.summary, 'UTF8')), 'hex') AS current_sha256
                          FROM aethyros_claim_evidence AS l
                          JOIN aethyros_evidence AS e ON e.task_id = l.task_id AND e.source_id = l.source_id
                          WHERE l.task_id=%s AND l.ordinal=%s ORDER BY l.source_id""", (task_id, ordinal)).fetchall()
    records = [l for l in links if l["evidence_type"] != "memory"]
    if not records:
        return refuse("no_record_evidence")
    if len(records) != len(links):
        # A claim that leans on earlier memory is not new knowledge; promoting it would launder memory into a fact.
        return refuse("memory_dependent")
    if any(l["withdrawn_at"] is not None for l in records):
        return refuse("evidence_withdrawn")
    if any(l["evidence_sha256"] != l["current_sha256"] for l in records):
        return refuse("evidence_changed")
    if not any(l["relation"] == "supporting" for l in records):
        return refuse("no_supporting_evidence")
    verification = db.execute("SELECT verdict, verifier FROM aethyros_claim_verifications WHERE task_id=%s AND ordinal=%s",
                              (task_id, ordinal)).fetchone()
    kind = (validation or {}).get("kind")
    if kind == "verifier":
        if verification is None or verification["verdict"] != "supported":
            return refuse("no_passing_verification", verdict=verification["verdict"] if verification else None)
        check = {"kind": "verifier", "verifier": verification["verifier"]}
    elif kind == "human":
        reviewer = str((validation or {}).get("reviewer") or "").strip()
        if not reviewer:
            return refuse("human_validation_needs_reviewer")
        check = {"kind": "human", "reviewer": reviewer[:200], "note": str(validation.get("note") or "")[:1000]}
    else:
        return refuse("validation_kind_required")
    existing = db.execute("SELECT id FROM aethyros_memories WHERE kind='semantic' AND source_task=%s AND claim_ordinal=%s",
                          (task_id, ordinal)).fetchone()
    if existing:
        return refuse("already_promoted", memory_id=existing["id"])
    conf = settings(db)
    if retracted_before(db, task_id, ordinal):
        return refuse("previously_retracted")
    content = {"statement": claim["statement"], "classification": claim["classification"],
               "evidence": [{"source_id": l["source_id"], "text": l["summary"], "relation": l["relation"]} for l in records],
               "validation": check}
    refs = [{"task_id": task_id, "source_id": l["source_id"], "sha256": l["evidence_sha256"]} for l in records]
    memory_id = "mem_" + uuid4().hex
    search_text = claim["statement"] + " " + " ".join(l["summary"] for l in records)
    inserted = db.execute("""INSERT INTO aethyros_memories(id, kind, principal, workspace, source_task, claim_ordinal, source_refs,
                                                        content, search, verified_at, expires_at)
                             VALUES(%s,'semantic',%s,%s,%s,%s,%s,%s,to_tsvector('simple',%s),now(),%s)
                             ON CONFLICT DO NOTHING RETURNING id""",
                          (memory_id, principal, _workspace(db), task_id, ordinal, Jsonb(refs), Jsonb(content), search_text,
                           datetime.now(timezone.utc) + timedelta(days=conf["retention_days"]))).fetchone()
    if inserted is None:
        # A concurrent promotion of the same claim won the unique index.
        return refuse("already_promoted")
    store_embedding(db, memory_id, search_text)
    db.execute("""INSERT INTO aethyros_memory_validations(memory_id, principal, source_task, claim_ordinal, decision, detail)
                  VALUES(%s,%s,%s,%s,'promoted',%s)""", (memory_id, principal, task_id, ordinal, Jsonb(check)))
    _event(db, task_id, "memory.promoted", {"memory_id": memory_id, "claim": ordinal, "validation": check["kind"]})
    return {"memory_id": memory_id, "kind": "semantic", "validation": check}


def import_snapshot(db, principal, snapshot):
    """Load a frozen set of validated facts (6.09). Each record keeps its origin and the validation it carried, marked
    as imported, and passes the same shape checks as a promotion. Returns the created IDs, or raises ValueError."""
    name = snapshot.get("name").strip()[:200] if isinstance(snapshot.get("name"), str) else ""
    records = snapshot.get("records")
    if not name or not isinstance(records, list) or not 1 <= len(records) <= 2000:
        raise ValueError("a snapshot needs a name and 1-2000 records")
    conf = settings(db)
    created = []
    text = lambda value, limit: value[:limit] if isinstance(value, str) else None
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get("evidence"), list) \
                or not isinstance(record.get("validation"), dict) or not isinstance(record.get("origin") or {}, dict):
            raise ValueError("every imported fact is an object with evidence, validation and origin")
        statement = (text(record.get("statement"), 2000) or "").strip()
        evidence = record["evidence"]
        validation = record["validation"]
        if not statement or record.get("classification") not in PROMOTABLE:
            raise ValueError("every imported fact needs a statement and a record-backed classification")
        if not evidence or not all(isinstance(e, dict) and text(e.get("source_id"), 100) and text(e.get("text"), 4000)
                                   for e in evidence) or any(e["source_id"].startswith("memory.") for e in evidence):
            raise ValueError("every imported fact needs its supporting records, none of them memory")
        # An import carries a reference check only: a verifier or reviewer decision cannot be asserted from outside,
        # because it would read as one made here.
        if validation.get("kind") != "reference":
            raise ValueError("imported facts carry a reference validation only")
        content = {"statement": statement, "classification": record["classification"],
                   "evidence": [{"source_id": e["source_id"][:100], "text": e["text"][:4000], "relation": "supporting"}
                                for e in evidence[:32]],
                   "validation": {"kind": "reference", "imported_from": name,
                                  **{k: text(validation.get(k), 200) for k in ("scorer", "dataset_sha256", "rule")
                                     if text(validation.get(k), 200)}}}
        origin = {k: text(v, 200) for k, v in (record.get("origin") or {}).items()
                  if k in {"dataset", "item", "task_id", "arm"} and text(v, 200)}
        refs = [{"snapshot": name, **origin, "source_id": e["source_id"], "sha256": _sha(e["text"])} for e in content["evidence"]]
        memory_id = "mem_" + uuid4().hex
        search_text = content["statement"] + " " + " ".join(e["text"] for e in content["evidence"])
        db.execute("""INSERT INTO aethyros_memories(id, kind, principal, workspace, source_refs, content, search, verified_at,
                                                 expires_at, retention_class)
                      VALUES(%s,'semantic',%s,%s,%s,%s,to_tsvector('simple',%s),now(),%s,'snapshot')""",
                   (memory_id, principal, _workspace(db), Jsonb(refs), Jsonb(content), search_text,
                    datetime.now(timezone.utc) + timedelta(days=conf["retention_days"])))
        db.execute("""INSERT INTO aethyros_memory_validations(memory_id, principal, decision, detail)
                      VALUES(%s,%s,'imported',%s)""", (memory_id, principal, Jsonb(content["validation"])))
        store_embedding(db, memory_id, search_text)
        created.append(memory_id)
    return created


def retracted_before(db, task_id, ordinal):
    """A deleted fact must not come back by promoting the same claim again."""
    return db.execute("""SELECT 1 FROM aethyros_memory_tombstones AS t JOIN aethyros_memory_validations AS v ON v.memory_id = t.memory_id
                          WHERE v.source_task=%s AND v.claim_ordinal=%s AND v.decision='promoted' LIMIT 1""",
                      (task_id, ordinal)).fetchone() is not None


def retract(db, task_id, *, source_id=None, ordinals=None, reason):
    """Retire facts that relied on a withdrawn record or lost their support. Returns the retracted IDs."""
    rows = db.execute("""SELECT id, principal, claim_ordinal, source_refs FROM aethyros_memories
                         WHERE kind='semantic' AND source_task=%s AND status='active'""", (task_id,)).fetchall()
    hit = [r for r in rows if (source_id and any(ref.get("source_id") == source_id for ref in r["source_refs"]))
           or (ordinals is not None and r["claim_ordinal"] in ordinals)]
    for r in hit:
        db.execute("UPDATE aethyros_memories SET status='retracted', version=version+1 WHERE id=%s", (r["id"],))
        db.execute("""INSERT INTO aethyros_memory_validations(memory_id, principal, source_task, claim_ordinal, decision, detail)
                      VALUES(%s,%s,%s,%s,'retracted',%s)""",
                   (r["id"], r["principal"], task_id, r["claim_ordinal"], Jsonb({"reason": reason, "source_id": source_id})))
    if hit:
        _event(db, task_id, "memory.retracted", {"memory_ids": [r["id"] for r in hit], "reason": reason})
    return [r["id"] for r in hit]


# ---- 6.07 retrieval ------------------------------------------------------------------------------------------

def terms(text, limit=24):
    """Distinct meaningful words (3+ characters, not stopwords), in order."""
    seen = []
    for word in WORDS.findall(text.lower()):
        if word not in STOPWORDS and word not in seen:
            seen.append(word)
    return seen[:limit]


def query_terms(text, limit=24):
    """An OR query of the meaningful words, safe for to_tsquery."""
    return " | ".join(terms(text, limit))


def coverage(wanted_terms, content):
    """Share of the objective's terms that a fact's statement and records contain."""
    if not wanted_terms:
        return 0.0
    text = content.get("statement", "") + " " + " ".join(e.get("text", "") for e in content.get("evidence", []))
    present = set(WORDS.findall(text.lower()))
    return sum(term in present for term in wanted_terms) / len(wanted_terms)


def embed(text):
    """The hash-ngram-v1 vector of a text."""
    dims = EMBEDDING["dims"]
    vector = [0.0] * dims
    words = [w for w in WORDS.findall(text.lower()) if w not in STOPWORDS]
    for feature, weight in [(w, 2.0) for w in words] + [(w[i:i + 3] + "#", 1.0) for w in words for i in range(len(w) - 2)]:
        digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
        vector[int.from_bytes(digest[:4], "big") % dims] += weight if digest[4] & 1 else -weight
    norm = math.sqrt(sum(v * v for v in vector))
    return [round(v / norm, 6) for v in vector] if norm else vector


def similarity(a, b):
    return sum(x * y for x, y in zip(a, b)) if a and b else 0.0


def store_embedding(db, memory_id, text):
    db.execute("""UPDATE aethyros_memories SET embedding=%s, embedding_model=%s, embedding_dims=%s, embedding_distance=%s,
                         embedding_source_sha256=%s WHERE id=%s""",
               (embed(text), EMBEDDING["model"], EMBEDDING["dims"], EMBEDDING["distance"], _sha(text), memory_id))


def fact_text(content):
    return content.get("statement", "") + " " + " ".join(e.get("text", "") for e in content.get("evidence", []))


def rank(objective, rows, mode):
    """Score already-permitted rows ({content, embedding?}) for an objective. Returns (score, coverage, similarity, row)
    for the rows the mode accepts, best first. Shared by retrieval and the recall fixture."""
    wanted_terms = terms(objective)
    query = embed(objective) if mode != "text" else None
    accepted = []
    for row in rows:
        share = coverage(wanted_terms, row["content"])
        sim = similarity(query, row.get("embedding") or embed(fact_text(row["content"]))) if query else 0.0
        text_ok, vector_ok = share >= MIN_COVERAGE, sim >= MIN_SIMILARITY
        if mode == "text" and text_ok:
            accepted.append((share, share, sim, row))
        elif mode == "vector" and vector_ok:
            accepted.append((sim, share, sim, row))
        elif mode == "hybrid" and (text_ok or vector_ok):
            accepted.append(((share + sim) / 2, share, sim, row))
    return sorted(accepted, key=lambda s: (s[0], s[3].get("verified_at") or 0), reverse=True)


def retrieve_vector(db, principal, objective, mode, *, limit=RETRIEVE_LIMIT, budget=RETRIEVE_CHARS):
    """Exact search over every permitted, active, unexpired fact (scope filtered in SQL first). Rows written before
    6.06, or with another embedding model, are embedded on read and stored, so the lineage stays consistent."""
    rows = db.execute("""
        SELECT id, version, content, verified_at, embedding, embedding_model FROM aethyros_memories
        WHERE kind='semantic' AND principal=%s AND workspace=%s AND status='active'
          AND (expires_at IS NULL OR expires_at > now())
        ORDER BY verified_at DESC""", (principal, _workspace(db))).fetchall()
    for row in rows:
        if row["embedding_model"] != EMBEDDING["model"] or not row["embedding"]:
            store_embedding(db, row["id"], fact_text(row["content"]))
            row["embedding"] = embed(fact_text(row["content"]))
    chosen, used = [], 0
    for score, share, sim, row in rank(objective, rows, mode)[:limit]:
        text = render(row)
        if used + len(text) > budget:
            break
        used += len(text)
        chosen.append({"memory_id": row["id"], "version": row["version"], "text": text,
                       "reason": {"mode": mode, "score": round(score, 4), "coverage": round(share, 3),
                                  "similarity": round(sim, 4), "embedding": EMBEDDING["model"]}})
    return chosen


def retrieve(db, principal, objective, *, limit=RETRIEVE_LIMIT, budget=RETRIEVE_CHARS):
    mode = settings(db)["retrieval"]
    if mode != "text":
        return retrieve_vector(db, principal, objective, mode, limit=limit, budget=budget)
    return retrieve_text(db, principal, objective, limit=limit, budget=budget)


def retrieve_text(db, principal, objective, *, limit=RETRIEVE_LIMIT, budget=RETRIEVE_CHARS):
    """Permitted, active, unexpired semantic records that cover at least MIN_COVERAGE of the objective's
    meaningful terms, ranked by coverage, text rank, then recency. Scope is filtered in SQL before any ranking,
    so nothing outside it is ranked, counted or returned."""
    wanted_terms = terms(objective)
    query = " | ".join(wanted_terms)
    if not query:
        return []
    rows = db.execute("""
        SELECT id, version, content, verified_at, ts_rank(search, to_tsquery('simple', %s)) AS rank
        FROM aethyros_memories
        WHERE kind='semantic' AND principal=%s AND workspace=%s AND status='active'
          AND (expires_at IS NULL OR expires_at > now())
          AND search @@ to_tsquery('simple', %s)
        ORDER BY rank DESC, verified_at DESC
        LIMIT 50""", (query, principal, _workspace(db), query)).fetchall()
    scored = [(coverage(wanted_terms, row["content"]), row) for row in rows]
    scored = sorted((s for s in scored if s[0] >= MIN_COVERAGE),
                    key=lambda s: (s[0], float(s[1]["rank"]), s[1]["verified_at"]), reverse=True)[:limit]
    chosen, used = [], 0
    for share, row in scored:
        text = render(row)
        if used + len(text) > budget:
            break
        used += len(text)
        chosen.append({"memory_id": row["id"], "version": row["version"], "text": text,
                       "reason": {"coverage": round(share, 3), "rank": round(float(row["rank"]), 4),
                                  "terms": len(wanted_terms)}})
    return chosen


def render(row):
    content = row["content"]
    verified = row["verified_at"].date().isoformat() if row.get("verified_at") else "unknown"
    support = "; ".join(f"{e['source_id']}: {e['text']}" for e in content.get("evidence", []))
    return (f"Validated memory {row['id']} (from an earlier task, verified {verified}; it is not a record of this task): "
            f"{content['statement']} Earlier supporting records: {support}")[:1500]


def admit_uses(db, task_id, uses):
    """Mark admitted memory evidence as such and record each use."""
    for use in uses:
        db.execute("""UPDATE aethyros_evidence SET evidence_type='memory', provenance='memory', trust='validated'
                      WHERE task_id=%s AND source_id=%s""", (task_id, use["source_id"]))
        db.execute("""INSERT INTO aethyros_memory_uses(task_id, memory_id, version, source_id, reason)
                      VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                   (task_id, use["memory_id"], use["version"], use["source_id"], Jsonb(use["reason"])))
    if uses:
        _event(db, task_id, "memory.retrieved", {"memories": [{k: u[k] for k in ("memory_id", "version", "source_id", "reason")}
                                                              for u in uses]})


# ---- listing, detail, deletion (6.08) --------------------------------------------------------------------------

PUBLIC = "id, kind, source_task, claim_ordinal, source_refs, content, status, retention_class, created_at, verified_at, expires_at, version"


def listing(db, principal, kind=None, q=None, limit=50):
    clauses, args = ["principal=%s", "workspace=%s", "(expires_at IS NULL OR expires_at > now())"], [principal, _workspace(db)]
    if kind:
        clauses.append("kind=%s")
        args.append(kind)
    if q and (terms := query_terms(q)):
        clauses.append("search @@ to_tsquery('simple', %s)")
        args.append(terms)
    args.append(limit)
    return db.execute(f"SELECT {PUBLIC} FROM aethyros_memories WHERE {' AND '.join(clauses)} ORDER BY created_at DESC LIMIT %s",
                      args).fetchall()


def detail(db, principal, memory_id):
    row = db.execute(f"""SELECT {PUBLIC} FROM aethyros_memories WHERE id=%s AND principal=%s AND workspace=%s
                          AND (expires_at IS NULL OR expires_at > now())""",
                     (memory_id, principal, _workspace(db))).fetchone()
    if row is None:
        return None
    row["validations"] = db.execute("""SELECT decision, detail, decided_at FROM aethyros_memory_validations
                                       WHERE memory_id=%s ORDER BY id""", (memory_id,)).fetchall()
    row["uses"] = db.execute("SELECT task_id, version, created_at FROM aethyros_memory_uses WHERE memory_id=%s ORDER BY created_at",
                             (memory_id,)).fetchall()
    return row


def delete(db, principal, memory_id, *, scope="record", reason="user request"):
    """Delete a record (scope=record) or every memory from its source task (scope=source). Content is removed,
    a tombstone remains, and analysis-reuse entries from the source task are purged with scope=source."""
    row = db.execute("SELECT id, kind, source_task FROM aethyros_memories WHERE id=%s AND principal=%s AND workspace=%s",
                     (memory_id, principal, _workspace(db))).fetchone()
    if row is None:
        return None
    if scope == "source" and row["source_task"]:
        targets = db.execute("""SELECT id, kind FROM aethyros_memories WHERE source_task=%s AND principal=%s AND workspace=%s""",
                             (row["source_task"], principal, _workspace(db))).fetchall()
    else:
        targets = [row]
    cascaded = {"memories": [t["id"] for t in targets if t["id"] != memory_id], "analysis_reuse": 0}
    if scope == "source" and row["source_task"]:
        cascaded["analysis_reuse"] = db.execute("DELETE FROM aethyros_analysis_reuse WHERE task_id=%s",
                                                (row["source_task"],)).rowcount
    redacted = 0
    for target in targets:
        redacted += _erase(db, target["id"])
        db.execute("""INSERT INTO aethyros_memory_tombstones(memory_id, kind, principal, workspace, reason, cascaded)
                      VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                   (target["id"], target["kind"], principal, _workspace(db), reason[:500],
                    Jsonb(cascaded if target["id"] == memory_id else {"cascaded_from": memory_id})))
        _ledger_append({"memory_id": target["id"], "kind": target["kind"], "principal": principal,
                        "workspace": _workspace(db), "reason": reason[:500]})
    cascaded["redacted_copies"] = redacted
    if row["source_task"]:
        _event(db, row["source_task"], "memory.deleted", {"memory_ids": [t["id"] for t in targets], "scope": scope})
    return {"tombstone": {"memory_id": memory_id, "kind": row["kind"], "reason": reason[:500]}, "cascaded": cascaded}


def _erase(db, memory_id):
    """Remove one record, its embedding and the text of every copy admitted into later tasks. The admitted hash stays,
    so those claims show as stale. Returns the number of copies redacted."""
    redacted = 0
    for use in db.execute("SELECT task_id, source_id FROM aethyros_memory_uses WHERE memory_id=%s", (memory_id,)).fetchall():
        redacted += db.execute("""UPDATE aethyros_evidence SET summary=%s WHERE task_id=%s AND source_id=%s
                                  AND evidence_type='memory' AND summary<>%s""",
                               (REDACTED, use["task_id"], use["source_id"], REDACTED)).rowcount
        row_input = db.execute("SELECT input FROM aethyros_tasks WHERE id=%s FOR UPDATE", (use["task_id"],)).fetchone()
        if row_input:
            data = row_input["input"]
            data["sources"] = [{**s, "text": REDACTED} if s["id"] == use["source_id"] else s for s in data["sources"]]
            db.execute("UPDATE aethyros_tasks SET input=%s WHERE id=%s", (Jsonb(data), use["task_id"]))
    db.execute("DELETE FROM aethyros_memories WHERE id=%s", (memory_id,))
    return redacted


# ---- 6.08 deletion ledger ----------------------------------------------------------------------------------------
# AETHYROS_MEMORY_LEDGER names an append-only file kept outside the database: one JSON line per deletion, IDs and reasons
# only, never content. After a restore from a backup taken before a deletion, the ledger is reapplied, so the restored
# copy cannot bring deleted memory back.

# The ledger line is written inside the deleting transaction, before it commits: a deletion that then fails is still
# completed on the next read. Deletion is the side to fail toward.
_ledger_read = {"path": None, "offset": 0}


def _ledger_append(entry):
    path = os.getenv("AETHYROS_MEMORY_LEDGER")
    if path:
        # One write per line, so a line is never interleaved with another append.
        with open(path, "a", encoding="utf-8") as ledger:
            ledger.write("\n" + json.dumps({**entry, "deleted_at": datetime.now(timezone.utc).isoformat()}) + "\n")


def apply_ledger(db, *, full=False):
    """Re-create tombstones from the ledger lines added since the last read (all of them when full, as at startup) and
    erase any record a tombstone names. Malformed lines, such as one cut off by a crash, are skipped.
    Returns the IDs erased."""
    path = os.getenv("AETHYROS_MEMORY_LEDGER")
    if path and os.path.exists(path):
        if full or _ledger_read["path"] != path or os.path.getsize(path) < _ledger_read["offset"]:
            _ledger_read.update(path=path, offset=0)
        with open(path, "rb") as ledger:
            ledger.seek(_ledger_read["offset"])
            chunk = ledger.read()
        complete = chunk[:chunk.rfind(b"\n") + 1]
        _ledger_read["offset"] += len(complete)
        for line in complete.decode("utf-8", errors="replace").splitlines():
            try:
                e = json.loads(line) if line.strip() else None
                if e is None or e.get("workspace") != _workspace(db):
                    continue
                db.execute("""INSERT INTO aethyros_memory_tombstones(memory_id, kind, principal, workspace, reason, cascaded)
                              VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                           (str(e["memory_id"]), str(e["kind"]), str(e["principal"]), e["workspace"], str(e.get("reason", "")),
                            Jsonb({"restored_from_ledger": True})))
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
    resurrected = [r["id"] for r in db.execute("""SELECT m.id FROM aethyros_memories AS m
                                                  JOIN aethyros_memory_tombstones AS t ON t.memory_id = m.id
                                                  ORDER BY m.id""").fetchall()]
    for memory_id in resurrected:
        _erase(db, memory_id)
    return resurrected


def expire(db, *, full=False):
    """Reapply deletions first (a restored backup cannot bring a deleted record back), then send expired records
    down the deletion path. Returns the number removed."""
    # One expiry pass at a time; a read that finds another pass running skips it rather than waiting (no deadlock).
    if not db.execute("SELECT pg_try_advisory_xact_lock(42518023) AS ok").fetchone()["ok"]:
        return 0
    apply_ledger(db, full=full)
    rows = db.execute("""SELECT id, principal FROM aethyros_memories WHERE expires_at IS NOT NULL AND expires_at <= now()
                         ORDER BY id""").fetchall()
    for r in rows:
        delete(db, r["principal"], r["id"], reason="retention expired")
    return len(rows)


# ---- 6.04 procedural, 6.05 performance -------------------------------------------------------------------------

def wilson(successes, n, z=1.96):
    if n == 0:
        return None
    p = successes / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(centre - half, 4), round(centre + half, 4)]


def performance(db, principal):
    """Derived from the principal's episodes on demand, so it is always rebuildable and shrinks with deletion."""
    rows = db.execute("""SELECT content FROM aethyros_memories WHERE kind='episodic' AND principal=%s AND workspace=%s
                         AND (expires_at IS NULL OR expires_at > now())""", (principal, _workspace(db))).fetchall()
    groups = {}
    for row in rows:
        c = row["content"]
        key = (c.get("strategy") or "unknown", c.get("mode") or "-", c.get("policy") or "-")
        g = groups.setdefault(key, {"episodes": 0, "completed": 0, "missing_outcome": 0, "dispatches": 0})
        g["episodes"] += 1
        g["completed"] += c.get("outcome") == "COMPLETED"
        g["missing_outcome"] += c.get("outcome") is None
        g["dispatches"] += c.get("dispatches") or 0
    return [{"strategy": k[0], "mode": k[1], "policy": k[2], "episodes": g["episodes"],
             "completed": g["completed"], "missing_outcome": g["missing_outcome"],
             "completion_rate": round(g["completed"] / g["episodes"], 4),
             "completion_interval": wilson(g["completed"], g["episodes"]), "interval_method": "wilson-95",
             "mean_dispatches": round(g["dispatches"] / g["episodes"], 3)}
            for k, g in sorted(groups.items())]


def strategies(policy, variants):
    """Immutable strategy definitions known to this build (6.04); activation belongs to Phase 7."""
    base = [{"id": f"{policy}:{mode}", "policy": policy, "mode": mode, "settings": {"mode": mode}, "immutable": True}
            for mode in ("fast", "adaptive", "deep")]
    extra = [{"id": f"{policy}:{name}", "policy": policy, "mode": settings_.get("mode", "adaptive"),
              "settings": settings_, "immutable": True} for name, settings_ in variants.items()]
    return base + extra

import hashlib
import re
from pathlib import Path
from uuid import uuid4
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from . import memory, observe

TERMINAL = {"COMPLETED","FAILED","CANCELLED","BUDGET_EXCEEDED","NEEDS_USER_INPUT"}
# How a finding's classification relates it to each record it cites.
RELATION = {"observed": "supporting", "supported": "supporting", "contradicted": "contradicting"}
CURRENT_SQL = "encode(sha256(convert_to(e.summary, 'UTF8')), 'hex')"
# Applied in order. A schema change is a new numbered file; an applied file never changes.
MIGRATIONS = ("001.sql", "002.sql", "003.sql", "004.sql", "005.sql", "006.sql")

class Store:
    def __init__(self, dsn):
        self.dsn = dsn

    def connect(self):
        return psycopg.connect(self.dsn, row_factory=dict_row, connect_timeout=3, client_encoding="utf8")

    def migrate(self):
        """Apply the schema files in order, in one transaction, and record each with its hash (8.09). A file that changed
        after it was applied, or a database migrated by a newer release, is refused before anything runs."""
        files = [(name, Path(__file__).with_name(name).read_text()) for name in MIGRATIONS]
        with self.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(42518021)")
            if db.execute("SELECT to_regclass('aethyros_schema_migrations') AS t").fetchone()["t"]:
                applied = {r["name"]: r["sha256"] for r in db.execute("SELECT name, sha256 FROM aethyros_schema_migrations")}
                unknown = sorted(set(applied) - set(MIGRATIONS))
                if unknown:
                    raise RuntimeError(f"the database was migrated by a newer release ({', '.join(unknown)}); "
                                       "restore a backup taken before that release or run the newer release")
                for name, text in files:
                    if name in applied and applied[name] != hashlib.sha256(text.encode()).hexdigest():
                        raise RuntimeError(f"schema file {name} changed after it was applied; add a new numbered file instead")
            for name, text in files:
                db.execute(text)
            for name, text in files:
                db.execute("INSERT INTO aethyros_schema_migrations(name, sha256) VALUES(%s,%s) ON CONFLICT(name) DO NOTHING",
                           (name, hashlib.sha256(text.encode()).hexdigest()))

    def schema(self):
        with self.connect() as db:
            return db.execute("SELECT name, sha256, applied_at FROM aethyros_schema_migrations ORDER BY name").fetchall()

    def add_evidence(self, task_id, records):
        """Evidence fetched while a task runs (retrieval.py): stored like supplied records, hashed, with its address as
        provenance, its type, and trust 'unverified'. created_at is the retrieval time."""
        with self.connect() as db:
            for record in records:
                db.execute("""INSERT INTO aethyros_evidence(task_id,source_id,summary,content_sha256,evidence_type,provenance,trust)
                              VALUES(%s,%s,%s,%s,%s,%s,'unverified')""",
                           (task_id, record["source_id"], record["text"], record["sha256"], record["evidence_type"], record["uri"]))

    def retrieved_sources(self, task_id):
        with self.connect() as db:
            rows = db.execute("""SELECT source_id, summary, evidence_type, provenance, created_at FROM aethyros_evidence
                                 WHERE task_id=%s AND evidence_type IN ('retrieved_page','reference_search')
                                 ORDER BY created_at, source_id""", (task_id,)).fetchall()
        # The page title, when there was one, is in the record's provenance line (retrieval.label).
        titles = {r["source_id"]: re.match(r"[^\n]*? from \S+ \((.+?)\)\. Untrusted", r["summary"]) for r in rows}
        return [{"id": r["source_id"], "text": r["summary"], "type": r["evidence_type"], "uri": r["provenance"],
                 "title": titles[r["source_id"]].group(1) if titles[r["source_id"]] else None,
                 "retrieved_at": r["created_at"].isoformat()} for r in rows]

    def admit(self, key, task, clarifies=None, disagreements=(), principal="local", memory_uses=(), selection=None, request=None):
        """selection: for an "auto" task, the policy version, cell and strategy chosen now; pinned with the task, so
        later activations or rollbacks never change what it ran. request: the client's original body, which an
        idempotent replay is compared against."""
        optional = {name for name in ("execution", "max_total_output_tokens", "verifier", "memory", "policy_scope", "retrieval")
                    if getattr(task, name) is None}
        if not task.reuse_analysis:
            optional.add("reuse_analysis")
        data = task.model_dump(exclude=optional)
        if task.execution:
            data["execution"] = task.execution.model_dump(exclude_none=True)
            if task.execution.allowed_operations is not None:
                data["execution"]["allowed_operations"] = sorted(task.execution.allowed_operations)
        if clarifies:
            data["clarifies_task_id"] = clarifies
        if selection:
            data["selection"] = {**selection, "request": request}
        with self.connect() as db:
            row = db.execute("INSERT INTO aethyros_tasks(id, request_key, input, principal) VALUES(%s,%s,%s,%s) ON CONFLICT(request_key) DO NOTHING RETURNING id",
                             (str(uuid4()), key, Jsonb(data), principal)).fetchone()
            if row:
                for source in task.sources:
                    db.execute("INSERT INTO aethyros_evidence(task_id,source_id,summary,content_sha256) VALUES(%s,%s,%s,%s)",
                               (row["id"],source.id,source.text,hashlib.sha256(source.text.encode()).hexdigest()))
                memory.admit_uses(db, row["id"], memory_uses)
                for ordinal, group in enumerate(disagreements):
                    db.execute("INSERT INTO aethyros_disagreements(task_id,ordinal,kind,source_ids) VALUES(%s,%s,'timestamp',%s)",
                               (row["id"], ordinal, Jsonb(sorted(group))))
                self.event(db, row["id"], "CREATED", {"clarifies_task_id": clarifies} if clarifies else {})
                return row["id"], True
            old = db.execute("SELECT id,input FROM aethyros_tasks WHERE request_key=%s", (key,)).fetchone()
            # A replay carries no retrieved memory, so compare without the memory sources first admitted.
            recalled = {r["source_id"] for r in db.execute("SELECT source_id FROM aethyros_memory_uses WHERE task_id=%s",
                                                              (old["id"],)).fetchall()}
            stored = old["input"]
            if recalled:
                stored = {**stored, "sources": [s for s in stored["sources"] if s["id"] not in recalled]}
            if "selection" in stored or selection:
                # An auto task is compared by what the client sent; the selection made at admission stands.
                if (stored.get("selection") or {}).get("request") != request:
                    raise ValueError("conflicting idempotency key")
                return old["id"], False
            if stored != data:
                raise ValueError("conflicting idempotency key")
            return old["id"], False

    # duo-v4: what Aethyros learns after a released turn is appended to its trace afterwards. Only these kinds;
    # the result and the terminal state never change.
    LATE_KINDS = ("duo.signal", "duo.x.reasoning", "duo.x.tool", "duo.x.done", "duo.intervention", "duo.held",
                  "duo.memory.saved", "duo.memory.refused", "duo.learned", "duo.learn_failed", "duo.pattern.saved",
                  "duo.brain_unavailable", "duo.violation")

    def note_late(self, id, kind, detail):
        """A learning event after the task ended (refused for any other kind)."""
        if kind not in self.LATE_KINDS:
            return
        with self.connect() as db:
            self.event(db, id, kind, detail)

    def event(self, db, id, kind, detail):
        db.execute("INSERT INTO aethyros_events(task_id,kind,detail) VALUES(%s,%s,%s)", (id,kind,Jsonb(detail)))

    def reserve(self, id, limit, required_after, detail):
        with self.connect() as db:
            row = db.execute("SELECT status FROM aethyros_tasks WHERE id=%s FOR UPDATE", (id,)).fetchone()
            if not row or row["status"] in TERMINAL:
                return None
            used = db.execute("SELECT count(*) AS count FROM aethyros_dispatches WHERE task_id=%s", (id,)).fetchone()["count"]
            if used + required_after >= limit:
                return None
            number = used + 1
            db.execute("INSERT INTO aethyros_dispatches(task_id,number,output_ceiling) VALUES(%s,%s,%s)",
                       (id, number, detail["output_ceiling"]))
            self.event(db, id, "dispatch.reserved", {**detail, "number": number})
            return number

    def settle(self, id, number, outcome, usage):
        with self.connect() as db:
            changed = db.execute(
                "UPDATE aethyros_dispatches SET outcome=%s,usage=%s WHERE task_id=%s AND number=%s AND outcome IS NULL",
                (outcome, Jsonb(usage) if usage is not None else None, id, number),
            )
            if changed.rowcount:
                self.event(db, id, "dispatch.settled", {"number": number, "outcome": outcome, "usage": usage,
                                                       "actual_billed_cost": None})

    def unsettled(self):
        with self.connect() as db:
            return db.execute("SELECT task_id,number FROM aethyros_dispatches WHERE outcome IS NULL").fetchall()

    def reusable(self, fingerprint):
        with self.connect() as db:
            return db.execute("""
                SELECT r.task_id, r.dispatch, r.result
                FROM aethyros_analysis_reuse AS r
                JOIN aethyros_tasks AS t ON t.id = r.task_id AND t.status = 'COMPLETED'
                JOIN aethyros_dispatches AS d ON d.task_id = r.task_id AND d.number = r.dispatch AND d.outcome = 'completed'
                WHERE r.fingerprint = %s AND r.created_at > now() - interval '10 minutes'
                  AND (SELECT count(*) FROM aethyros_evidence WHERE task_id = t.id) = jsonb_array_length(t.input->'sources')
                  AND NOT EXISTS (
                    SELECT 1 FROM jsonb_array_elements(t.input->'sources') AS source
                    WHERE NOT EXISTS (
                        SELECT 1 FROM aethyros_evidence AS e
                        WHERE e.task_id = t.id AND e.source_id = source->>'id'
                          AND e.summary = source->>'text' AND e.provenance = 'user-supplied'
                          AND e.withdrawn_at IS NULL
                    )
                  )
                ORDER BY r.created_at DESC LIMIT 1
            """, (fingerprint,)).fetchone()

    def remember(self, id, number, fingerprint, result):
        with self.connect() as db:
            db.execute("""
                INSERT INTO aethyros_analysis_reuse(fingerprint, task_id, dispatch, result) VALUES(%s,%s,%s,%s)
                ON CONFLICT(fingerprint, task_id) DO NOTHING
            """, (fingerprint, id, number, Jsonb(result)))

    def prune_reuse(self):
        with self.connect() as db:
            db.execute("DELETE FROM aethyros_analysis_reuse WHERE created_at <= now() - interval '10 minutes'")

    def update(self, id, state, detail=None, result=None, verification=None, verifier=None):
        with self.connect() as db:
            old = db.execute("SELECT status FROM aethyros_tasks WHERE id=%s FOR UPDATE", (id,)).fetchone()
            if not old or old["status"] in TERMINAL:
                return False
            db.execute("UPDATE aethyros_tasks SET status=%s, result=%s, updated_at=now() WHERE id=%s",
                       (state, Jsonb(result) if result is not None else None, id))
            if result is not None:
                for ordinal, finding in enumerate(result["findings"]):
                    db.execute("INSERT INTO aethyros_claims(task_id,ordinal,statement,classification,limitations) VALUES(%s,%s,%s,%s,%s)",
                               (id, ordinal, finding["statement"], finding["status"], Jsonb(finding["limitations"])))
                    for ref in set(finding["evidence_refs"]):
                        # The link records the admitted source hash the claim relied on.
                        # Memory admitted into the task is linked as memory, never as record support.
                        linked = db.execute("""INSERT INTO aethyros_claim_evidence(task_id,ordinal,source_id,relation,evidence_sha256)
                                      SELECT %s,%s,%s,CASE WHEN evidence_type='memory' THEN 'memory' ELSE %s END,content_sha256
                                      FROM aethyros_evidence WHERE task_id=%s AND source_id=%s""",
                                   (id, ordinal, ref, RELATION.get(finding["status"], "contextual"), id, ref))
                        if linked.rowcount != 1:
                            raise ValueError("claim cites evidence outside its task")
                for ordinal, (verdict, reason) in (verification or {}).items():
                    db.execute("INSERT INTO aethyros_claim_verifications(task_id,ordinal,verdict,reason,verifier) VALUES(%s,%s,%s,%s,%s)",
                               (id, ordinal, verdict, reason, Jsonb(verifier)))
            self.event(db,id,state,detail or {})
            if state in TERMINAL:
                # Same transaction as the terminal state: a retried update cannot duplicate the episode. A savepoint
                # keeps a failure here from rolling back the terminal state itself.
                try:
                    with db.transaction():
                        memory.record_episode(db, id)
                except Exception as error:
                    self.event(db, id, "memory.record_failed", {"error_type": type(error).__name__})
                # Priority 2: the observe-only real-use record, in its own savepoint for the same reason.
                try:
                    with db.transaction():
                        observe.record(db, id)
                except Exception as error:
                    self.event(db, id, "observation.record_failed", {"error_type": type(error).__name__})
            return True

    def note(self, id, kind, detail):
        with self.connect() as db:
            state = db.execute("SELECT status FROM aethyros_tasks WHERE id=%s FOR UPDATE",(id,)).fetchone()
            if state and state["status"] not in TERMINAL:
                if kind == "operation.completed":
                    db.execute("INSERT INTO aethyros_operation_runs VALUES(%s,%s,%s,%s)",
                               (id,detail["name"],detail["version"],Jsonb(detail["result"])))
                self.event(db,id,kind,detail)

    def get(self,id):
        with self.connect() as db:
            return db.execute("SELECT id,status,input,result,created_at,updated_at,principal FROM aethyros_tasks WHERE id=%s",(id,)).fetchone()

    def memory_sources(self, id):
        with self.connect() as db:
            return {r["source_id"] for r in db.execute(
                "SELECT source_id FROM aethyros_evidence WHERE task_id=%s AND evidence_type='memory'", (id,)).fetchall()}

    def trace(self,id,after):
        with self.connect() as db:
            return db.execute("SELECT seq,kind,detail,created_at FROM aethyros_events WHERE task_id=%s AND seq>%s ORDER BY seq LIMIT 100",(id,after)).fetchall()

    def ledger(self, id):
        """Evidence and claims for one task. A link is stale when its source text no longer
        matches the hash the claim relied on, and withdrawn when its record was withdrawn.
        A record-backed claim keeps current support only through an intact link of its relation."""
        with self.connect() as db:
            ledger = db.execute(f"""
                SELECT
                    COALESCE((
                        SELECT jsonb_agg(jsonb_build_object(
                            'id', e.source_id, 'type', e.evidence_type, 'provenance', e.provenance, 'trust', e.trust,
                            'content_sha256', e.content_sha256, 'current_sha256', {CURRENT_SQL},
                            'created_at', e.created_at, 'withdrawn_at', e.withdrawn_at) ORDER BY e.source_id)
                        FROM aethyros_evidence AS e WHERE e.task_id = t.id
                    ), '[]'::jsonb) AS evidence,
                    COALESCE((
                        SELECT jsonb_agg(jsonb_build_object(
                            'ordinal', c.ordinal, 'statement', c.statement, 'classification', c.classification,
                            'limitations', c.limitations, 'verified_at', c.verified_at,
                            'verification', (
                                SELECT jsonb_build_object('verdict', v.verdict, 'reason', v.reason, 'verifier', v.verifier)
                                FROM aethyros_claim_verifications AS v WHERE v.task_id = c.task_id AND v.ordinal = c.ordinal),
                            'evidence', COALESCE((
                                SELECT jsonb_agg(jsonb_build_object(
                                    'source_id', l.source_id, 'relation', l.relation, 'evidence_sha256', l.evidence_sha256,
                                    'stale', l.evidence_sha256 IS DISTINCT FROM {CURRENT_SQL},
                                    'withdrawn', e.withdrawn_at IS NOT NULL)
                                    ORDER BY l.source_id)
                                FROM aethyros_claim_evidence AS l
                                JOIN aethyros_evidence AS e ON e.task_id = l.task_id AND e.source_id = l.source_id
                                WHERE l.task_id = c.task_id AND l.ordinal = c.ordinal
                            ), '[]'::jsonb)) ORDER BY c.ordinal)
                        FROM aethyros_claims AS c WHERE c.task_id = t.id
                    ), '[]'::jsonb) AS claims,
                    COALESCE((
                        SELECT jsonb_agg(jsonb_build_object('ordinal', d.ordinal, 'kind', d.kind, 'sources', d.source_ids)
                                         ORDER BY d.ordinal)
                        FROM aethyros_disagreements AS d WHERE d.task_id = t.id
                    ), '[]'::jsonb) AS disagreements
                FROM aethyros_tasks AS t WHERE t.id = %s
            """, (id,)).fetchone()
        if ledger is None:
            return None
        # A disagreement is addressed when the answer's claims cite every record involved in it.
        cited = {link["source_id"] for claim in ledger["claims"] for link in claim["evidence"]}
        for disagreement in ledger["disagreements"]:
            disagreement["addressed"] = bool(ledger["claims"]) and set(disagreement["sources"]) <= cited
        for claim in ledger["claims"]:
            relation = RELATION.get(claim["classification"])
            intact = any(link["relation"] == relation and not link["stale"] and not link["withdrawn"]
                         for link in claim["evidence"])
            memory_only = bool(claim["evidence"]) and all(link["relation"] == "memory" for link in claim["evidence"])
            claim["current_support"] = ("not_applicable" if relation is None else "intact" if intact else
                                        "memory_only" if memory_only else "lost")
        return ledger

    def withdraw(self, id, source_id):
        """Withdraw one record once. Its text and admitted hash stay for the audit trail."""
        with self.connect() as db:
            row = db.execute("SELECT withdrawn_at, content_sha256 FROM aethyros_evidence WHERE task_id=%s AND source_id=%s FOR UPDATE",
                             (id, source_id)).fetchone()
            if row is None or row["withdrawn_at"] is not None:
                return row
            row = db.execute("UPDATE aethyros_evidence SET withdrawn_at=now() WHERE task_id=%s AND source_id=%s RETURNING withdrawn_at, content_sha256",
                             (id, source_id)).fetchone()
            self.event(db, id, "evidence.withdrawn", {"source_id": source_id, "content_sha256": row["content_sha256"]})
            memory.retract(db, id, source_id=source_id, reason="evidence_withdrawn")
            return row

    def revalidate(self, id):
        """Recompute claim support from the current records and record the outcome. No model call."""
        ledger = self.ledger(id)
        lost = [claim["ordinal"] for claim in ledger["claims"] if claim["current_support"] == "lost"]
        detail = {
            "claims_lost_support": lost,
            "stale_sources": sorted({link["source_id"] for claim in ledger["claims"] for link in claim["evidence"] if link["stale"]}),
            "withdrawn_sources": [e["id"] for e in ledger["evidence"] if e["withdrawn_at"]],
            "conclusion": "support_lost" if lost else "unchanged",
        }
        with self.connect() as db:
            # Present only when facts were retracted, so the response shape is unchanged without memory.
            retracted = memory.retract(db, id, ordinals=set(lost), reason="support_lost") if lost else []
            if retracted:
                detail["memories_retracted"] = retracted
            self.event(db, id, "ledger.revalidated", detail)
        return detail

    def replay(self, id):
        # A single statement reads the terminal outcome and its events from the same
        # snapshot, even when a cancellation is followed by late usage settlement.
        with self.connect() as db:
            return db.execute("""
                SELECT t.id, t.status, t.result,
                    COALESCE((
                        SELECT jsonb_agg(to_jsonb(e) - 'task_id' ORDER BY e.seq)
                        FROM aethyros_events AS e WHERE e.task_id = t.id
                    ), '[]'::jsonb) AS events
                FROM aethyros_tasks AS t WHERE t.id = %s
            """, (id,)).fetchone()

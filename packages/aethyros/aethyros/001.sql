CREATE TABLE IF NOT EXISTS aethyros_tasks (
 id text PRIMARY KEY, request_key text UNIQUE NOT NULL, input jsonb NOT NULL,
 status text NOT NULL DEFAULT 'CREATED', result jsonb,
 created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
 CHECK ((status = 'COMPLETED') = (result IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS aethyros_events (
 seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, task_id text NOT NULL REFERENCES aethyros_tasks(id),
 kind text NOT NULL, detail jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS aethyros_events_task ON aethyros_events(task_id, seq);

CREATE TABLE IF NOT EXISTS aethyros_dispatches (
 task_id text REFERENCES aethyros_tasks(id),
 number integer NOT NULL,
 outcome text,
 output_ceiling integer,
 usage jsonb,
 PRIMARY KEY(task_id, number)
);

CREATE TABLE IF NOT EXISTS aethyros_analysis_reuse (
 fingerprint text NOT NULL,
 task_id text NOT NULL,
 dispatch integer NOT NULL,
 result jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(fingerprint, task_id),
 FOREIGN KEY(task_id, dispatch) REFERENCES aethyros_dispatches(task_id, number) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS aethyros_workspace (
 singleton boolean PRIMARY KEY DEFAULT true CHECK(singleton), directory text NOT NULL
);
CREATE TABLE IF NOT EXISTS aethyros_evidence (
 task_id text REFERENCES aethyros_tasks(id), source_id text, summary text NOT NULL,
 provenance text NOT NULL DEFAULT 'user-supplied', PRIMARY KEY(task_id, source_id)
);
CREATE TABLE IF NOT EXISTS aethyros_operation_runs (
 task_id text REFERENCES aethyros_tasks(id), operation text, version integer NOT NULL,
 result jsonb NOT NULL, PRIMARY KEY(task_id,operation)
);
CREATE TABLE IF NOT EXISTS aethyros_claims (
 task_id text REFERENCES aethyros_tasks(id), ordinal integer, statement text NOT NULL,
 classification text NOT NULL, limitations jsonb NOT NULL, PRIMARY KEY(task_id,ordinal)
);
CREATE TABLE IF NOT EXISTS aethyros_claim_evidence (
 task_id text, ordinal integer, source_id text,
 FOREIGN KEY(task_id,ordinal) REFERENCES aethyros_claims(task_id,ordinal),
 FOREIGN KEY(task_id,source_id) REFERENCES aethyros_evidence(task_id,source_id),
 PRIMARY KEY(task_id,ordinal,source_id)
);

-- Phase 4.01-4.02: normalized evidence and an integrity-checked claim ledger. Additive and
-- idempotent so an existing task database upgrades in place on the next start.
ALTER TABLE aethyros_evidence ADD COLUMN IF NOT EXISTS evidence_type text NOT NULL DEFAULT 'user_record';
ALTER TABLE aethyros_evidence ADD COLUMN IF NOT EXISTS trust text NOT NULL DEFAULT 'unverified';
ALTER TABLE aethyros_evidence ADD COLUMN IF NOT EXISTS content_sha256 text;
ALTER TABLE aethyros_evidence ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now();
-- Rows admitted before the hash existed get the hash of their current text.
UPDATE aethyros_evidence SET content_sha256 = encode(sha256(convert_to(summary, 'UTF8')), 'hex') WHERE content_sha256 IS NULL;
-- Claims written before this column existed keep NULL rather than the migration time.
ALTER TABLE aethyros_claims ADD COLUMN IF NOT EXISTS verified_at timestamptz;
ALTER TABLE aethyros_claims ALTER COLUMN verified_at DROP NOT NULL;
ALTER TABLE aethyros_claims ALTER COLUMN verified_at SET DEFAULT now();
ALTER TABLE aethyros_claim_evidence ADD COLUMN IF NOT EXISTS relation text NOT NULL DEFAULT 'supporting';
-- Hash of the source text the claim relied on, so a later edit or withdrawal stays visible.
ALTER TABLE aethyros_claim_evidence ADD COLUMN IF NOT EXISTS evidence_sha256 text;
-- Links written before the ledger upgrade have no hash: derive their relation from the claim and take
-- the record's admitted hash. New links are always written with both, so this touches legacy rows only.
UPDATE aethyros_claim_evidence AS l SET relation = CASE c.classification
  WHEN 'contradicted' THEN 'contradicting' WHEN 'observed' THEN 'supporting' WHEN 'supported' THEN 'supporting'
  ELSE 'contextual' END
 FROM aethyros_claims AS c WHERE c.task_id = l.task_id AND c.ordinal = l.ordinal AND l.evidence_sha256 IS NULL;
UPDATE aethyros_claim_evidence AS l SET evidence_sha256 = e.content_sha256
 FROM aethyros_evidence AS e WHERE e.task_id = l.task_id AND e.source_id = l.source_id AND l.evidence_sha256 IS NULL;
-- Disagreements detected between supplied records at admission. Kept even when one record has
-- higher trust, so the answer and its audit can show whether each disagreement was addressed.
CREATE TABLE IF NOT EXISTS aethyros_disagreements (
 task_id text REFERENCES aethyros_tasks(id), ordinal integer, kind text NOT NULL, source_ids jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(task_id, ordinal)
);
-- A withdrawn record keeps its text and hash for the audit trail; it no longer supports claims.
ALTER TABLE aethyros_evidence ADD COLUMN IF NOT EXISTS withdrawn_at timestamptz;
-- Per-claim verdicts from an independent verifier model for the released answer.
CREATE TABLE IF NOT EXISTS aethyros_claim_verifications (
 task_id text, ordinal integer,
 verdict text NOT NULL CHECK (verdict IN ('supported','unsupported','contradicted','not_checkable')),
 reason text NOT NULL, verifier jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(task_id, ordinal),
 FOREIGN KEY(task_id, ordinal) REFERENCES aethyros_claims(task_id, ordinal)
);

DO $$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'aethyros_claims_classification') THEN
  ALTER TABLE aethyros_claims ADD CONSTRAINT aethyros_claims_classification
   CHECK (classification IN ('observed','supported','inferred','hypothesis','unknown','contradicted'));
 END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'aethyros_claim_evidence_relation') THEN
  ALTER TABLE aethyros_claim_evidence ADD CONSTRAINT aethyros_claim_evidence_relation
   CHECK (relation IN ('supporting','contradicting','contextual'));
 END IF;
END $$;

-- A claim without linked evidence must be labeled inferred, hypothesis or unknown. Checked at
-- commit because the claim row is written before its evidence links.
CREATE OR REPLACE FUNCTION aethyros_claim_needs_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.classification IN ('observed','supported','contradicted') AND NOT EXISTS (
  SELECT 1 FROM aethyros_claim_evidence WHERE task_id = NEW.task_id AND ordinal = NEW.ordinal
 ) THEN
  RAISE EXCEPTION 'aethyros claim % needs evidence', NEW.ordinal USING ERRCODE = '23514';
 END IF;
 RETURN NULL;
END $$;
DO $$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_trigger WHERE tgname = 'aethyros_claim_needs_evidence') THEN
  CREATE CONSTRAINT TRIGGER aethyros_claim_needs_evidence AFTER INSERT ON aethyros_claims
   DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION aethyros_claim_needs_evidence();
 END IF;
END $$;

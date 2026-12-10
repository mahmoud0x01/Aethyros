-- Phase 6 · Permissioned memory. One table for episodic, semantic and procedural records sharing the ownership,
-- provenance, retention and deletion columns (6.01); performance memory is a derived view over episodes (6.05).

-- Principals: who may read and write. The local token is principal 'local'; extra tokens map to named principals.
ALTER TABLE aethyros_tasks ADD COLUMN IF NOT EXISTS principal text NOT NULL DEFAULT 'local';

CREATE TABLE IF NOT EXISTS aethyros_memory_settings (
    workspace text PRIMARY KEY,
    settings jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS aethyros_memories (
    id text PRIMARY KEY,
    kind text NOT NULL CHECK (kind IN ('episodic', 'semantic', 'procedural')),
    principal text NOT NULL,
    workspace text NOT NULL,
    source_task text,
    claim_ordinal integer,
    source_refs jsonb NOT NULL DEFAULT '[]',
    content jsonb NOT NULL,
    search tsvector,
    status text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'stale', 'retracted')),
    retention_class text NOT NULL DEFAULT 'standard',
    created_at timestamptz NOT NULL DEFAULT now(),
    verified_at timestamptz,
    expires_at timestamptz,
    version integer NOT NULL DEFAULT 1
);
-- One episode per task result; one semantic record per promoted claim.
CREATE UNIQUE INDEX IF NOT EXISTS aethyros_memories_episode ON aethyros_memories(source_task) WHERE kind = 'episodic';
CREATE UNIQUE INDEX IF NOT EXISTS aethyros_memories_claim ON aethyros_memories(source_task, claim_ordinal) WHERE kind = 'semantic';
CREATE INDEX IF NOT EXISTS aethyros_memories_scope ON aethyros_memories(principal, workspace, kind, status);
CREATE INDEX IF NOT EXISTS aethyros_memories_search ON aethyros_memories USING gin(search);

-- Every promotion decision, accepted or refused, with its reason.
CREATE TABLE IF NOT EXISTS aethyros_memory_validations (
    id bigserial PRIMARY KEY,
    memory_id text,
    principal text NOT NULL,
    source_task text NOT NULL,
    claim_ordinal integer NOT NULL,
    decision text NOT NULL CHECK (decision IN ('promoted', 'refused', 'retracted', 'stale')),
    detail jsonb NOT NULL,
    decided_at timestamptz NOT NULL DEFAULT now()
);

-- A deleted record leaves only this: no content, no statement, no search text.
CREATE TABLE IF NOT EXISTS aethyros_memory_tombstones (
    memory_id text PRIMARY KEY,
    kind text NOT NULL,
    principal text NOT NULL,
    workspace text NOT NULL,
    reason text NOT NULL,
    cascaded jsonb NOT NULL DEFAULT '{}',
    deleted_at timestamptz NOT NULL DEFAULT now()
);

-- Which memory a task was given, at which version, and why (6.07).
CREATE TABLE IF NOT EXISTS aethyros_memory_uses (
    task_id text NOT NULL,
    memory_id text NOT NULL,
    version integer NOT NULL,
    source_id text NOT NULL,
    reason jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (task_id, memory_id)
);

-- Memory admitted into a task is evidence of its own kind: a claim citing only memory is not record-backed.
DO $$ BEGIN
 IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'aethyros_claim_evidence_relation') THEN
  ALTER TABLE aethyros_claim_evidence DROP CONSTRAINT aethyros_claim_evidence_relation;
 END IF;
 ALTER TABLE aethyros_claim_evidence ADD CONSTRAINT aethyros_claim_evidence_relation
  CHECK (relation IN ('supporting', 'contradicting', 'contextual', 'memory'));
END $$;

-- 6.09: imported snapshot facts have no source task; their validation is recorded as 'imported'.
ALTER TABLE aethyros_memory_validations ALTER COLUMN source_task DROP NOT NULL;
ALTER TABLE aethyros_memory_validations ALTER COLUMN claim_ordinal DROP NOT NULL;
ALTER TABLE aethyros_memory_validations DROP CONSTRAINT IF EXISTS aethyros_memory_validations_decision_check;
ALTER TABLE aethyros_memory_validations ADD CONSTRAINT aethyros_memory_validations_decision_check
    CHECK (decision IN ('promoted', 'refused', 'retracted', 'stale', 'imported'));

-- 6.06: one local embedding per fact, with its origin, so a model change or a stale vector is detectable.
-- A vector is removed with its record; deletion lineage is the record's tombstone.
ALTER TABLE aethyros_memories ADD COLUMN IF NOT EXISTS embedding real[];
ALTER TABLE aethyros_memories ADD COLUMN IF NOT EXISTS embedding_model text;
ALTER TABLE aethyros_memories ADD COLUMN IF NOT EXISTS embedding_dims integer;
ALTER TABLE aethyros_memories ADD COLUMN IF NOT EXISTS embedding_distance text;
ALTER TABLE aethyros_memories ADD COLUMN IF NOT EXISTS embedding_source_sha256 text;

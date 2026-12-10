-- Phase 7 · strategy-selection policy registry. A policy changes which strategy an "auto" task runs, nothing else.
CREATE TABLE IF NOT EXISTS aethyros_policies (
    key text PRIMARY KEY,                       -- name@version
    name text NOT NULL,
    version integer NOT NULL,
    config jsonb NOT NULL,                      -- immutable: mapping, feature version, strategy space, default
    config_sha256 text NOT NULL,
    training jsonb NOT NULL DEFAULT '{}',       -- training and evaluation dataset versions, evidence per cell
    evaluation jsonb,                           -- the evaluation job's report (guardrails, intervals, coverage)
    state text NOT NULL CHECK (state IN ('DRAFT', 'EVALUATING', 'APPROVED', 'ACTIVE', 'REJECTED', 'RETIRED')),
    rationale text NOT NULL DEFAULT '',
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    evaluated_at timestamptz,
    approved_by text,
    approved_at timestamptz,
    rollback_target text,
    UNIQUE (name, version)
);

-- One active version per rollout scope, enforced by the primary key.
CREATE TABLE IF NOT EXISTS aethyros_policy_active (
    scope text PRIMARY KEY,
    policy_key text NOT NULL REFERENCES aethyros_policies(key),
    previous_key text REFERENCES aethyros_policies(key),
    activated_at timestamptz NOT NULL DEFAULT now(),
    activated_by text NOT NULL
);

-- Permanent audit record of every policy decision. IDs, states, actors and reasons only.
CREATE TABLE IF NOT EXISTS aethyros_policy_audit (
    id bigserial PRIMARY KEY,
    policy_key text NOT NULL,
    scope text,
    action text NOT NULL,
    actor text NOT NULL,
    from_state text,
    to_state text,
    detail jsonb NOT NULL DEFAULT '{}',
    request_key text UNIQUE,                    -- idempotent activation and rollback
    at timestamptz NOT NULL DEFAULT now()
);

-- The registry and its audit cannot be rewritten through ordinary updates of past audit rows.
CREATE OR REPLACE FUNCTION aethyros_policy_audit_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'the policy audit record is append-only';
END $$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS aethyros_policy_audit_no_change ON aethyros_policy_audit;
CREATE TRIGGER aethyros_policy_audit_no_change BEFORE UPDATE OR DELETE ON aethyros_policy_audit
    FOR EACH ROW EXECUTE FUNCTION aethyros_policy_audit_append_only();

-- A policy's configuration never changes after creation.
CREATE OR REPLACE FUNCTION aethyros_policy_config_immutable() RETURNS trigger AS $$
BEGIN
    IF NEW.config IS DISTINCT FROM OLD.config OR NEW.config_sha256 IS DISTINCT FROM OLD.config_sha256
       OR NEW.name IS DISTINCT FROM OLD.name OR NEW.version IS DISTINCT FROM OLD.version THEN
        RAISE EXCEPTION 'a policy version is immutable; create a new version';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS aethyros_policy_immutable ON aethyros_policies;
CREATE TRIGGER aethyros_policy_immutable BEFORE UPDATE ON aethyros_policies
    FOR EACH ROW EXECUTE FUNCTION aethyros_policy_config_immutable();

-- Each scope's activation history, popped by rollback (7.07).
CREATE TABLE IF NOT EXISTS aethyros_policy_history (
    seq bigserial PRIMARY KEY,
    scope text NOT NULL,
    policy_key text NOT NULL REFERENCES aethyros_policies(key),
    at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS aethyros_policy_history_scope ON aethyros_policy_history(scope, seq);

DROP TRIGGER IF EXISTS aethyros_policy_audit_no_truncate ON aethyros_policy_audit;
CREATE TRIGGER aethyros_policy_audit_no_truncate BEFORE TRUNCATE ON aethyros_policy_audit
    FOR EACH STATEMENT EXECUTE FUNCTION aethyros_policy_audit_append_only();

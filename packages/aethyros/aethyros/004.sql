-- Phase 8 · release hardening: migration ledger, scope permissions, server-side evaluation, real-use observations.

-- 8.09 Which schema files were applied, with their content hash. A changed file is refused, not silently re-run.
CREATE TABLE IF NOT EXISTS aethyros_schema_migrations (
    name text PRIMARY KEY,
    sha256 text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now()
);

-- One append-only function for every Phase 8 record that must never be rewritten.
CREATE OR REPLACE FUNCTION aethyros_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END $$ LANGUAGE plpgsql;

-- 8.04 Principal-to-scope permissions. Naming a scope is not permission to use it: a principal other than the owner
-- may use a policy scope only while it holds a grant. The default scope needs no grant.
CREATE TABLE IF NOT EXISTS aethyros_scope_grants (
    scope text NOT NULL,
    principal text NOT NULL,
    granted_by text NOT NULL,
    granted_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (scope, principal)
);

-- Every grant, revocation and refused use of a scope. Identifiers only.
CREATE TABLE IF NOT EXISTS aethyros_access_audit (
    id bigserial PRIMARY KEY,
    action text NOT NULL,
    actor text NOT NULL,
    scope text,
    principal text,
    detail jsonb NOT NULL DEFAULT '{}',
    at timestamptz NOT NULL DEFAULT now()
);
DROP TRIGGER IF EXISTS aethyros_access_audit_no_change ON aethyros_access_audit;
CREATE TRIGGER aethyros_access_audit_no_change BEFORE UPDATE OR DELETE ON aethyros_access_audit
    FOR EACH ROW EXECUTE FUNCTION aethyros_append_only();
DROP TRIGGER IF EXISTS aethyros_access_audit_no_truncate ON aethyros_access_audit;
CREATE TRIGGER aethyros_access_audit_no_truncate BEFORE TRUNCATE ON aethyros_access_audit
    FOR EACH STATEMENT EXECUTE FUNCTION aethyros_append_only();

-- Priority 3 · evaluation inputs, stored by content hash and immutable once stored.
CREATE TABLE IF NOT EXISTS aethyros_eval_inputs (
    sha256 text PRIMARY KEY,
    kind text NOT NULL CHECK (kind IN ('items', 'declaration', 'rubric_patch', 'runs')),
    body bytea NOT NULL,
    size integer NOT NULL,
    uploaded_by text NOT NULL,
    uploaded_at timestamptz NOT NULL DEFAULT now()
);
DROP TRIGGER IF EXISTS aethyros_eval_inputs_no_change ON aethyros_eval_inputs;
CREATE TRIGGER aethyros_eval_inputs_no_change BEFORE UPDATE OR DELETE ON aethyros_eval_inputs
    FOR EACH ROW EXECUTE FUNCTION aethyros_append_only();
DROP TRIGGER IF EXISTS aethyros_eval_inputs_no_truncate ON aethyros_eval_inputs;
CREATE TRIGGER aethyros_eval_inputs_no_truncate BEFORE TRUNCATE ON aethyros_eval_inputs
    FOR EACH STATEMENT EXECUTE FUNCTION aethyros_append_only();

-- Every evaluation the service computed itself, with the hashes of what it read and of what it produced.
CREATE TABLE IF NOT EXISTS aethyros_evaluations (
    id bigserial PRIMARY KEY,
    policy_key text NOT NULL REFERENCES aethyros_policies(key),
    inputs jsonb NOT NULL,
    report jsonb NOT NULL,
    report_sha256 text NOT NULL,
    code_sha256 text NOT NULL,
    computed_by text NOT NULL,
    at timestamptz NOT NULL DEFAULT now()
);
DROP TRIGGER IF EXISTS aethyros_evaluations_no_change ON aethyros_evaluations;
CREATE TRIGGER aethyros_evaluations_no_change BEFORE UPDATE OR DELETE ON aethyros_evaluations
    FOR EACH ROW EXECUTE FUNCTION aethyros_append_only();
DROP TRIGGER IF EXISTS aethyros_evaluations_no_truncate ON aethyros_evaluations;
CREATE TRIGGER aethyros_evaluations_no_truncate BEFORE TRUNCATE ON aethyros_evaluations
    FOR EACH STATEMENT EXECUTE FUNCTION aethyros_append_only();

-- A policy's evaluation is written once. It can never be replaced, so an approval always refers to the evaluation it
-- was given on.
CREATE OR REPLACE FUNCTION aethyros_policy_evaluation_once() RETURNS trigger AS $$
BEGIN
    IF OLD.evaluation IS NOT NULL AND NEW.evaluation IS DISTINCT FROM OLD.evaluation THEN
        RAISE EXCEPTION 'a policy evaluation is recorded once and cannot be replaced';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS aethyros_policy_evaluation_once ON aethyros_policies;
CREATE TRIGGER aethyros_policy_evaluation_once BEFORE UPDATE ON aethyros_policies
    FOR EACH ROW EXECUTE FUNCTION aethyros_policy_evaluation_once();

-- Priority 2 · real-use observations, observe-only. Nothing in the service reads them to choose a strategy or change a
-- policy. No task text is stored: features, identifiers, counts, costs and decisions only.
CREATE TABLE IF NOT EXISTS aethyros_observations (
    task_id text PRIMARY KEY REFERENCES aethyros_tasks(id) ON DELETE CASCADE,
    principal text NOT NULL,
    schema_version text NOT NULL,
    scope text,
    policy_key text,
    features jsonb NOT NULL,
    selection jsonb NOT NULL,
    operations jsonb NOT NULL,
    verification jsonb NOT NULL,
    cost jsonb NOT NULL,
    completion jsonb NOT NULL,
    recorded_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS aethyros_observations_expiry ON aethyros_observations(expires_at);

-- Independent outcome assessments, made by a person or a scorer outside the run. Append-only; the latest counts.
CREATE TABLE IF NOT EXISTS aethyros_observation_assessments (
    id bigserial PRIMARY KEY,
    task_id text NOT NULL REFERENCES aethyros_observations(task_id) ON DELETE CASCADE,
    assessor text NOT NULL,
    method text NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('correct', 'partially_correct', 'incorrect', 'not_assessable')),
    unsupported_claims integer CHECK (unsupported_claims >= 0),
    note text NOT NULL DEFAULT '',
    at timestamptz NOT NULL DEFAULT now()
);
-- Assessments are removed only with their observation (retention or deletion), never edited.
CREATE OR REPLACE FUNCTION aethyros_assessment_no_edit() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'an assessment cannot be edited; record a new one';
END $$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS aethyros_assessment_no_edit ON aethyros_observation_assessments;
CREATE TRIGGER aethyros_assessment_no_edit BEFORE UPDATE ON aethyros_observation_assessments
    FOR EACH ROW EXECUTE FUNCTION aethyros_assessment_no_edit();

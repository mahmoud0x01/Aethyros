-- Aethyros knowledge (duo-v4, ADR 0019): what Aethyros learned in earlier sessions, for recall in later ones.
--   knowledge    what is known about a subject (a project or path, a service, a system), with the subject's state when
--                learned (fingerprint), so a later session can tell what changed since
--   technique    how a kind of problem was solved, and when that applies
--   episode      one session in a paragraph: what was asked, what was done, how it ended
--   abstraction  a principle shared by two or more sessions, with when it applies and the memories it generalizes
-- Written by Aethyros's brain after a session (learn lens), validated by code; read by Aethyros at the start of a turn, when
-- the worker's tools reach a known project, when the worker struggles or asks for help, and by the worker through the
-- Aethyros MCP server. Never treated as evidence for a claim: the worker is told it is memory, with its date.
CREATE TABLE IF NOT EXISTS aethyros_knowledge (
    id bigserial PRIMARY KEY,
    principal text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('knowledge', 'technique', 'episode', 'abstraction')),
    subject text NOT NULL DEFAULT '',
    anchors text[] NOT NULL DEFAULT '{}',
    title text NOT NULL,
    body text NOT NULL,
    applies text NOT NULL DEFAULT '',
    evidence jsonb NOT NULL DEFAULT '[]',
    sources bigint[] NOT NULL DEFAULT '{}',
    fingerprint jsonb,
    task_id text,
    session text,
    confidence real NOT NULL DEFAULT 0.7,
    uses integer NOT NULL DEFAULT 0,
    superseded_by bigint REFERENCES aethyros_knowledge(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS aethyros_knowledge_anchors ON aethyros_knowledge USING gin (anchors);
CREATE INDEX IF NOT EXISTS aethyros_knowledge_text ON aethyros_knowledge
    USING gin (to_tsvector('simple', subject || ' ' || title || ' ' || body || ' ' || applies));
CREATE INDEX IF NOT EXISTS aethyros_knowledge_current ON aethyros_knowledge (principal, kind) WHERE superseded_by IS NULL;

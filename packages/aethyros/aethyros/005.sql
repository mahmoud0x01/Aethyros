-- Pattern memory (duo-v2, ADR 0017): problems met in earlier tasks, their causes and fixes. Written by Aethyros when its
-- brain diagnosed a failure (or the worker fixed one Aethyros was investigating), and by the worker through the Aethyros
-- MCP tool; searched by both.
CREATE TABLE IF NOT EXISTS aethyros_patterns (
    id bigserial PRIMARY KEY,
    signature_hash text NOT NULL,
    signature text NOT NULL,
    cause text NOT NULL DEFAULT '',
    fix text NOT NULL DEFAULT '',
    objective text NOT NULL DEFAULT '',
    source text NOT NULL DEFAULT 'aethyros' CHECK (source IN ('aethyros', 'worker')),
    uses integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS aethyros_patterns_hash ON aethyros_patterns (signature_hash);
CREATE INDEX IF NOT EXISTS aethyros_patterns_text ON aethyros_patterns
    USING gin (to_tsvector('simple', signature || ' ' || cause || ' ' || fix));

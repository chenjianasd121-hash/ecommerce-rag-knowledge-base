CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE shops (
    id text PRIMARY KEY,
    name text NOT NULL
);

CREATE TABLE users (
    id text PRIMARY KEY,
    password_hash text NOT NULL,
    enabled boolean NOT NULL DEFAULT true
);

CREATE TABLE memberships (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id text NOT NULL REFERENCES users(id),
    role text NOT NULL CHECK (role IN ('buyer', 'merchant', 'shop_admin', 'platform_admin')),
    shop_id text REFERENCES shops(id),
    UNIQUE NULLS NOT DISTINCT (user_id, role, shop_id),
    CHECK ((role IN ('merchant', 'shop_admin')) = (shop_id IS NOT NULL))
);

CREATE TABLE sessions (
    token_hash text PRIMARY KEY,
    membership_id bigint NOT NULL REFERENCES memberships(id) ON DELETE CASCADE,
    csrf_token text NOT NULL,
    expires_at timestamptz NOT NULL
);

CREATE TABLE documents (
    id uuid PRIMARY KEY,
    title text NOT NULL,
    visibility text NOT NULL CHECK (
        visibility IN ('platform_public', 'platform_merchant', 'shop_public', 'shop_internal')
    ),
    shop_id text REFERENCES shops(id),
    active_version_id uuid,
    CHECK ((visibility IN ('shop_public', 'shop_internal')) = (shop_id IS NOT NULL))
);

CREATE TABLE document_versions (
    id uuid PRIMARY KEY,
    document_id uuid NOT NULL REFERENCES documents(id),
    version int NOT NULL CHECK (version > 0),
    filename text NOT NULL,
    source bytea NOT NULL,
    index_status text NOT NULL CHECK (index_status IN ('queued', 'running', 'ready', 'failed')),
    index_error text,
    claim_id uuid,
    lease_until timestamptz,
    embedding_profile text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (document_id, version),
    UNIQUE (document_id, id)
);

ALTER TABLE documents ADD CONSTRAINT active_version_belongs_to_document
    FOREIGN KEY (id, active_version_id) REFERENCES document_versions(document_id, id);

CREATE TABLE chunks (
    id uuid PRIMARY KEY,
    version_id uuid NOT NULL REFERENCES document_versions(id),
    ordinal int NOT NULL,
    section text NOT NULL,
    line_start int NOT NULL,
    line_end int NOT NULL,
    body text NOT NULL,
    embedding vector NOT NULL,
    UNIQUE (version_id, ordinal),
    CHECK (line_start > 0 AND line_end >= line_start)
);

CREATE TABLE conversations (
    id uuid PRIMARY KEY,
    user_id text NOT NULL REFERENCES users(id),
    role text NOT NULL CHECK (role IN ('buyer', 'merchant')),
    shop_id text NOT NULL REFERENCES shops(id)
);

CREATE TABLE answers (
    id uuid PRIMARY KEY,
    conversation_id uuid NOT NULL REFERENCES conversations(id),
    question text NOT NULL,
    body text NOT NULL,
    status text NOT NULL CHECK (status IN ('answered', 'insufficient_evidence', 'rule_conflict')),
    mode text NOT NULL CHECK (mode IN ('mock', 'real')),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE citations (
    id uuid PRIMARY KEY,
    answer_id uuid NOT NULL REFERENCES answers(id),
    chunk_id uuid NOT NULL REFERENCES chunks(id),
    ordinal int NOT NULL,
    UNIQUE (answer_id, ordinal)
);

CREATE TABLE audit_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor text NOT NULL REFERENCES users(id),
    document_id uuid NOT NULL REFERENCES documents(id),
    action text NOT NULL,
    from_version uuid REFERENCES document_versions(id),
    to_version uuid REFERENCES document_versions(id),
    created_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE documents ADD COLUMN fixture_key text UNIQUE;

ALTER TABLE document_versions
    ADD COLUMN index_attempts int NOT NULL DEFAULT 0,
    ADD COLUMN index_requested_by text REFERENCES users(id);

ALTER TABLE chunks ADD COLUMN source_page int CHECK (source_page > 0);

CREATE TABLE answer_feedback (
    answer_id uuid PRIMARY KEY REFERENCES answers(id),
    rating text NOT NULL CHECK (rating IN ('helpful', 'unhelpful')),
    reason text CHECK (reason IN ('incomplete', 'irrelevant', 'citation_unclear', 'other')),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((rating = 'helpful') = (reason IS NULL))
);

CREATE INDEX conversation_workspace ON conversations (user_id, role, shop_id);
CREATE INDEX answers_by_conversation ON answers (conversation_id, created_at, id);
CREATE INDEX audit_by_document ON audit_events (document_id, created_at DESC);

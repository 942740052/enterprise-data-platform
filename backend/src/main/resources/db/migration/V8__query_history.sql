CREATE TABLE query_history (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    principal_id bigint NOT NULL REFERENCES principal(id),
    workspace_id bigint NOT NULL REFERENCES workspace(id),
    dataset_id bigint NOT NULL,
    statement_text text NOT NULL CHECK (length(statement_text) BETWEEN 1 AND 4000),
    release_id bigint NOT NULL,
    row_count integer NOT NULL,
    elapsed_ms bigint NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (workspace_id, dataset_id) REFERENCES metric_dataset(workspace_id, id)
);
CREATE INDEX query_history_by_user ON query_history(principal_id, workspace_id, id DESC);

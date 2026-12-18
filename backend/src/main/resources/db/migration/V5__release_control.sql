CREATE TABLE release_operator (
    principal_id bigint NOT NULL,
    workspace_id bigint NOT NULL,
    PRIMARY KEY (principal_id, workspace_id),
    FOREIGN KEY (principal_id, workspace_id)
        REFERENCES pipeline_operator (principal_id, workspace_id) ON DELETE CASCADE
);

ALTER TABLE metric_dataset ADD UNIQUE (workspace_id, id);

CREATE TABLE release_operation (
    id uuid PRIMARY KEY,
    workspace_id bigint NOT NULL REFERENCES workspace (id),
    dataset_id bigint NOT NULL,
    principal_id bigint NOT NULL REFERENCES principal (id),
    actor_name text NOT NULL,
    action text NOT NULL CHECK (action IN ('ROLLBACK', 'RESUME')),
    idempotency_key uuid NOT NULL,
    expected_release_id bigint NOT NULL CHECK (expected_release_id > 0),
    expected_revision bigint NOT NULL CHECK (expected_revision > 0),
    target_release_id bigint NOT NULL CHECK (target_release_id > 0 AND target_release_id <> expected_release_id),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 500),
    status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'SUCCEEDED', 'FAILED')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    error_code text,
    UNIQUE (principal_id, action, idempotency_key),
    FOREIGN KEY (workspace_id, dataset_id) REFERENCES metric_dataset (workspace_id, id),
    CHECK ((status = 'PENDING') = (finished_at IS NULL)),
    CHECK ((status = 'FAILED') = (error_code IS NOT NULL))
);
CREATE INDEX pending_release_operations ON release_operation (created_at, id) WHERE status = 'PENDING';
CREATE INDEX workspace_release_operations ON release_operation (workspace_id, created_at DESC, id DESC);

CREATE TABLE release_audit (
    operation_id uuid NOT NULL REFERENCES release_operation (id),
    status text NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    error_code text,
    PRIMARY KEY (operation_id, status)
);

CREATE FUNCTION record_release_transition() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND (OLD.status <> 'PENDING' OR NEW.status = 'PENDING') THEN
        RAISE EXCEPTION 'Invalid operation transition';
    END IF;
    INSERT INTO release_audit (operation_id, status, error_code) VALUES (NEW.id, NEW.status, NEW.error_code);
    RETURN NEW;
END
$$;
CREATE TRIGGER audit_release_operation AFTER INSERT OR UPDATE ON release_operation
    FOR EACH ROW EXECUTE FUNCTION record_release_transition();

CREATE VIEW release_dispatch AS
SELECT op.id, w.slug AS workspace_slug, d.slug AS dataset_slug, op.action, op.expected_release_id,
       op.expected_revision, op.target_release_id, permission.principal_id IS NOT NULL AS authorized
FROM release_operation op
JOIN workspace w ON w.id = op.workspace_id
JOIN metric_dataset d ON d.id = op.dataset_id AND d.workspace_id = w.id
LEFT JOIN release_operator permission ON permission.principal_id = op.principal_id
    AND permission.workspace_id = op.workspace_id;

GRANT USAGE ON SCHEMA public TO release_worker;
GRANT SELECT ON release_dispatch TO release_worker;
GRANT SELECT (id, status, created_at), UPDATE (status, finished_at, error_code)
    ON release_operation TO release_worker;
GRANT INSERT ON release_audit TO release_worker;

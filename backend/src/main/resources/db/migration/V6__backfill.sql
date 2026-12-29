CREATE TABLE backfill (
    id uuid PRIMARY KEY,
    workspace_id bigint NOT NULL,
    dataset_id bigint NOT NULL,
    FOREIGN KEY (workspace_id, dataset_id) REFERENCES metric_dataset (workspace_id, id),
    requester bigint NOT NULL REFERENCES principal (id),
    requester_name text NOT NULL,
    request_key uuid NOT NULL,
    UNIQUE (requester, request_key),
    reviewer bigint REFERENCES principal (id) CHECK (reviewer <> requester),
    reviewer_name text,
    expected_release_id bigint NOT NULL,
    expected_revision bigint NOT NULL,
    date_from date NOT NULL,
    date_to date NOT NULL CHECK (date_to >= date_from),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 500),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    status text NOT NULL DEFAULT 'SUBMITTED'
        CHECK (status IN ('SUBMITTED','REJECTED','APPROVED','SUCCEEDED','FAILED')),
    batch_id bigint,
    error_code text,
    CHECK ((status = 'SUBMITTED') = (reviewer IS NULL)),
    CHECK ((status = 'FAILED') = (error_code IS NOT NULL)),
    CHECK (status <> 'SUCCEEDED' OR batch_id IS NOT NULL)
);
CREATE INDEX backfill_history ON backfill (workspace_id, created_at DESC);
CREATE INDEX backfill_queue ON backfill (created_at) WHERE status = 'APPROVED';

CREATE TABLE backfill_audit (
    operation_id uuid REFERENCES backfill (id),
    status text,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor bigint REFERENCES principal (id),
    error_code text,
    batch_id bigint,
    PRIMARY KEY (operation_id, status)
);

CREATE FUNCTION audit_backfill() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND NOT (
        (OLD.status = 'SUBMITTED' AND NEW.status IN ('APPROVED','REJECTED')) OR
        (OLD.status = 'APPROVED' AND NEW.status IN ('SUCCEEDED','FAILED'))
    ) THEN RAISE EXCEPTION 'Invalid backfill transition'; END IF;
    INSERT INTO backfill_audit (operation_id, status, actor, error_code, batch_id)
    VALUES (NEW.id, NEW.status, CASE WHEN NEW.status = 'SUBMITTED' THEN NEW.requester
        WHEN NEW.status IN ('APPROVED','REJECTED') THEN NEW.reviewer END, NEW.error_code, NEW.batch_id);
    RETURN NEW;
END
$$;
CREATE TRIGGER record_backfill AFTER INSERT OR UPDATE ON backfill
    FOR EACH ROW EXECUTE FUNCTION audit_backfill();

CREATE VIEW backfill_dispatch AS
SELECT b.id, w.slug AS workspace, d.slug AS dataset, b.date_from, b.date_to,
       b.expected_release_id, b.expected_revision,
       (SELECT count(*) = 2 FROM release_operator r WHERE r.workspace_id = b.workspace_id
        AND r.principal_id IN (b.requester,b.reviewer)) AS authorized
FROM backfill b JOIN workspace w ON w.id = b.workspace_id JOIN metric_dataset d ON d.id = b.dataset_id
WHERE b.status = 'APPROVED';

GRANT SELECT ON backfill_dispatch TO release_worker;
GRANT SELECT (id, status, created_at), UPDATE (status, error_code, batch_id) ON backfill TO release_worker;
GRANT INSERT ON backfill_audit TO release_worker;

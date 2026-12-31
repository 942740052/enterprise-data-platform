-- The current incident remains the same through retries and acknowledgement.
CREATE TABLE alert_incident (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace_id bigint NOT NULL REFERENCES workspace(id),
    kind text NOT NULL CHECK (kind IN ('PIPELINE_FAILED','SOURCE_LAG','RELEASE_PINNED','INTAKE_FAILED','INTAKE_STALLED')),
    resource_key text NOT NULL,
    label text NOT NULL,
    reference_id bigint NOT NULL,
    diagnostic_code text,
    data_as_of timestamptz,
    opened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    acknowledged_at timestamptz,
    acknowledged_by bigint REFERENCES principal(id),
    note text CHECK (length(btrim(note)) BETWEEN 1 AND 280),
    resolved_at timestamptz,
    CHECK ((acknowledged_at IS NULL) = (acknowledged_by IS NULL)),
    CHECK ((acknowledged_at IS NULL) = (note IS NULL))
);
CREATE UNIQUE INDEX alert_active ON alert_incident(workspace_id, kind, resource_key) WHERE resolved_at IS NULL;
CREATE INDEX alert_history ON alert_incident(workspace_id, id DESC);
CREATE INDEX intake_latest_closed ON intake_job(connection_id, source_table, coalesce(plan_id,0), id DESC)
    WHERE status <> 'QUEUED';

-- Updated only after a successful scan. A failed scan cannot close existing incidents.
CREATE TABLE alert_scan (
    monitor text PRIMARY KEY CHECK (monitor IN ('PIPELINE','INTAKE')),
    observed_at timestamptz NOT NULL
);

-- Transactional outbox. No destination URL, credential, business data or acknowledgement text.
CREATE TABLE alert_delivery (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    incident_id bigint NOT NULL REFERENCES alert_incident(id),
    transition text NOT NULL CHECK (transition IN ('OPENED','RESOLVED')),
    reference_id bigint NOT NULL,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    state text NOT NULL CHECK (state IN ('SKIPPED','PENDING','SENT','FAILED')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3),
    next_attempt_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (incident_id, transition)
);
CREATE INDEX alert_delivery_ready ON alert_delivery(next_attempt_at, id) WHERE state='PENDING';

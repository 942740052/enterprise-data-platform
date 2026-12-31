\getenv writer_password WAREHOUSE_WRITER_PASSWORD
\getenv reader_password WAREHOUSE_READER_PASSWORD
\getenv worker_password RELEASE_WORKER_PASSWORD

SELECT 'CREATE ROLE warehouse_writer LOGIN' WHERE NOT EXISTS (
    SELECT FROM pg_roles WHERE rolname = 'warehouse_writer'
) \gexec
SELECT 'CREATE ROLE warehouse_reader LOGIN' WHERE NOT EXISTS (
    SELECT FROM pg_roles WHERE rolname = 'warehouse_reader'
) \gexec
ALTER ROLE warehouse_writer PASSWORD :'writer_password';
ALTER ROLE warehouse_reader PASSWORD :'reader_password';
SELECT 'CREATE ROLE release_worker LOGIN' WHERE NOT EXISTS (
    SELECT FROM pg_roles WHERE rolname = 'release_worker'
) \gexec
ALTER ROLE release_worker PASSWORD :'worker_password';
GRANT CONNECT ON DATABASE warehouse, platform TO release_worker;
GRANT CONNECT, CREATE ON DATABASE warehouse TO warehouse_writer;
GRANT CONNECT ON DATABASE platform TO warehouse_writer;
GRANT CONNECT ON DATABASE warehouse TO warehouse_reader;

SET ROLE warehouse_writer;

CREATE SCHEMA IF NOT EXISTS retail_ods_trade;
CREATE SCHEMA IF NOT EXISTS techops_ods_service_desk;
CREATE SCHEMA IF NOT EXISTS metrics_pub;

CREATE TABLE IF NOT EXISTS retail_ods_trade.payments (
    payment_id text PRIMARY KEY,
    order_id text NOT NULL,
    store_id text NOT NULL,
    currency text NOT NULL,
    status text NOT NULL,
    event_at timestamptz NOT NULL,
    amount_minor bigint NOT NULL
);

CREATE TABLE IF NOT EXISTS retail_ods_trade.refunds (
    refund_id text PRIMARY KEY,
    payment_id text NOT NULL,
    currency text NOT NULL,
    status text NOT NULL,
    succeeded_at timestamptz NOT NULL,
    delivered_at timestamptz NOT NULL,
    amount_minor bigint NOT NULL
);

CREATE TABLE IF NOT EXISTS metrics_pub.release (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace_slug text NOT NULL,
    dataset_slug text NOT NULL,
    digest text NOT NULL,
    covered_from date NOT NULL,
    covered_to date NOT NULL CHECK (covered_to >= covered_from),
    data_as_of timestamptz NOT NULL,
    UNIQUE (workspace_slug, dataset_slug, digest),
    UNIQUE (workspace_slug, dataset_slug, id)
);

CREATE TABLE IF NOT EXISTS metrics_pub.active_release (
    workspace_slug text NOT NULL,
    dataset_slug text NOT NULL,
    release_id bigint NOT NULL,
    PRIMARY KEY (workspace_slug, dataset_slug),
    FOREIGN KEY (workspace_slug, dataset_slug, release_id)
        REFERENCES metrics_pub.release (workspace_slug, dataset_slug, id)
);
ALTER TABLE metrics_pub.active_release ADD COLUMN IF NOT EXISTS revision bigint NOT NULL DEFAULT 1;
ALTER TABLE metrics_pub.active_release ADD COLUMN IF NOT EXISTS resume_release_id bigint
    REFERENCES metrics_pub.release (id);

-- A platform operation can be delivered again after a crash between database commits.
CREATE TABLE IF NOT EXISTS metrics_pub.release_receipt (
    operation_id uuid PRIMARY KEY,
    workspace_slug text NOT NULL,
    dataset_slug text NOT NULL,
    action text NOT NULL CHECK (action IN ('ROLLBACK', 'RESUME')),
    expected_release_id bigint NOT NULL,
    expected_revision bigint NOT NULL,
    target_release_id bigint NOT NULL,
    error_code text,
    processed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE IF NOT EXISTS metrics_pub.metric_event (
    release_id bigint NOT NULL REFERENCES metrics_pub.release (id),
    metric_key text NOT NULL,
    event_key text NOT NULL,
    biz_date date NOT NULL,
    scope_key text NOT NULL,
    amount_minor bigint,
    entity_key text,
    CHECK ((amount_minor IS NULL) <> (entity_key IS NULL)),
    PRIMARY KEY (release_id, metric_key, event_key)
);

CREATE INDEX IF NOT EXISTS metric_event_by_scope_date
    ON metrics_pub.metric_event (release_id, scope_key, biz_date);

COMMENT ON COLUMN metrics_pub.metric_event.amount_minor IS
    'Numeric contribution in the metric base unit (payment cents or duration milliseconds).';

CREATE TABLE IF NOT EXISTS techops_ods_service_desk.tickets (
    ticket_id text PRIMARY KEY,
    team_id text NOT NULL,
    created_at timestamptz NOT NULL,
    resolved_at timestamptz,
    status text NOT NULL
);

CREATE TABLE IF NOT EXISTS metrics_pub.pipeline_run (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace_slug text NOT NULL,
    dataset_slug text NOT NULL,
    scheduled_for timestamptz,
    attempt integer NOT NULL CHECK (attempt > 0),
    status text NOT NULL CHECK (status IN ('RUNNING', 'SUCCEEDED', 'FAILED', 'INTERRUPTED')),
    phase text NOT NULL CHECK (phase IN ('extract', 'build', 'publish')),
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz,
    source_reference text,
    release_id bigint REFERENCES metrics_pub.release (id),
    error_kind text,
    UNIQUE (workspace_slug, dataset_slug, scheduled_for, attempt),
    CHECK ((status = 'RUNNING') = (finished_at IS NULL)),
    CHECK ((status = 'SUCCEEDED') = (release_id IS NOT NULL))
);

GRANT USAGE ON SCHEMA metrics_pub TO warehouse_reader;
GRANT SELECT ON metrics_pub.release, metrics_pub.active_release, metrics_pub.metric_event TO warehouse_reader;

ALTER TABLE metrics_pub.pipeline_run ADD COLUMN IF NOT EXISTS diagnostic_code text;
ALTER TABLE metrics_pub.pipeline_run ADD COLUMN IF NOT EXISTS backfill_id uuid;
CREATE UNIQUE INDEX IF NOT EXISTS one_run_per_backfill ON metrics_pub.pipeline_run(backfill_id)
    WHERE backfill_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS metrics_pub.ingest_batch (
    workspace_slug text NOT NULL,
    dataset_slug text NOT NULL,
    ingest_digest text NOT NULL CHECK (ingest_digest ~ '^[0-9a-f]{64}$'),
    mode text NOT NULL CHECK (mode IN ('snapshot', 'incremental', 'partition_snapshot')),
    input_rows bigint NOT NULL CHECK (input_rows >= 0),
    source_epoch uuid,
    lower_revision bigint CHECK (lower_revision >= 0),
    upper_revision bigint CHECK (upper_revision >= 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_slug, dataset_slug, ingest_digest),
    CHECK ((source_epoch IS NULL) = (upper_revision IS NULL)),
    CHECK ((mode = 'incremental') = (lower_revision IS NOT NULL)),
    CHECK (mode <> 'incremental' OR
        (upper_revision IS NOT NULL AND input_rows = upper_revision - lower_revision))
);

CREATE TABLE IF NOT EXISTS metrics_pub.ingest_head (
    workspace_slug text NOT NULL,
    dataset_slug text NOT NULL,
    ingest_digest text NOT NULL,
    PRIMARY KEY (workspace_slug, dataset_slug),
    FOREIGN KEY (workspace_slug, dataset_slug, ingest_digest)
        REFERENCES metrics_pub.ingest_batch (workspace_slug, dataset_slug, ingest_digest)
);

ALTER TABLE metrics_pub.pipeline_run ADD COLUMN IF NOT EXISTS ingest_digest text;
ALTER TABLE metrics_pub.pipeline_run ADD COLUMN IF NOT EXISTS project_digest text
    CHECK (project_digest ~ '^[0-9a-f]{64}$');

CREATE TABLE IF NOT EXISTS metrics_pub.quality_result (
    run_id bigint NOT NULL REFERENCES metrics_pub.pipeline_run (id),
    rule_code text NOT NULL CHECK (rule_code ~ '^[a-z][a-z0-9_]{0,99}$'),
    rule_name text NOT NULL,
    guidance text NOT NULL,
    outcome text NOT NULL CHECK (outcome IN ('PASS', 'FAIL', 'SKIPPED', 'ERROR')),
    failures bigint CHECK (failures >= 0),
    checked_at timestamptz NOT NULL DEFAULT transaction_timestamp(),
    PRIMARY KEY (run_id, rule_code),
    CHECK ((outcome IN ('PASS', 'FAIL')) = (failures IS NOT NULL)),
    CHECK (outcome <> 'PASS' OR failures = 0)
);

CREATE OR REPLACE VIEW metrics_pub.quality_summary AS
SELECT run.workspace_slug, run.dataset_slug, run.id AS batch_id, run.status AS run_status,
       run.release_id, run.project_digest, result.rule_code, result.rule_name,
       result.guidance, result.outcome, result.failures, result.checked_at
FROM metrics_pub.quality_result result JOIN metrics_pub.pipeline_run run ON run.id = result.run_id;

CREATE INDEX IF NOT EXISTS pipeline_run_by_workspace
    ON metrics_pub.pipeline_run (workspace_slug, id DESC);

CREATE INDEX IF NOT EXISTS latest_settled_run
    ON metrics_pub.pipeline_run (workspace_slug, dataset_slug, id DESC) WHERE status <> 'RUNNING';

CREATE INDEX IF NOT EXISTS successful_release_run
    ON metrics_pub.pipeline_run (workspace_slug, dataset_slug, release_id, id DESC)
    WHERE status = 'SUCCEEDED' AND project_digest IS NOT NULL;

CREATE TABLE IF NOT EXISTS metrics_pub.quality_contract (
    project_digest text PRIMARY KEY CHECK (project_digest ~ '^[a-f0-9]{64}$'),
    required_rules text[] NOT NULL CHECK (cardinality(required_rules) > 0)
);

CREATE TABLE IF NOT EXISTS metrics_pub.metric_lineage (
    run_id bigint NOT NULL REFERENCES metrics_pub.pipeline_run (id),
    metric_id text NOT NULL,
    metric_name text NOT NULL,
    unit text NOT NULL,
    definition text NOT NULL,
    connector text NOT NULL,
    model_name text NOT NULL,
    source_table text NOT NULL,
    PRIMARY KEY (run_id, metric_id, source_table)
);
GRANT SELECT ON metrics_pub.metric_lineage TO warehouse_reader;

CREATE OR REPLACE VIEW metrics_pub.release_candidate AS
SELECT r.workspace_slug, r.dataset_slug, r.id AS release_id, r.covered_from, r.covered_to,
       r.data_as_of, evidence.id AS batch_id, evidence.finished_at, evidence.project_digest
FROM metrics_pub.release r JOIN LATERAL (
    SELECT run.id, run.finished_at, run.project_digest FROM metrics_pub.pipeline_run run
    JOIN metrics_pub.quality_contract contract USING (project_digest)
    WHERE run.workspace_slug = r.workspace_slug AND run.dataset_slug = r.dataset_slug
      AND run.release_id = r.id AND run.status = 'SUCCEEDED' AND run.project_digest IS NOT NULL
      AND (SELECT bool_and(outcome = 'PASS')
               AND array_agg(rule_code ORDER BY rule_code COLLATE "C") = contract.required_rules
           FROM metrics_pub.quality_result WHERE run_id = run.id)
    ORDER BY run.id DESC LIMIT 1
) evidence ON true;

GRANT USAGE ON SCHEMA metrics_pub TO release_worker;
GRANT SELECT ON metrics_pub.release_candidate TO warehouse_reader, release_worker;
GRANT SELECT ON metrics_pub.release, metrics_pub.active_release, metrics_pub.metric_event TO release_worker;
GRANT UPDATE (release_id, revision, resume_release_id) ON metrics_pub.active_release TO release_worker;
GRANT SELECT, INSERT ON metrics_pub.release_receipt TO release_worker;

-- An in-flight retry must not hide the last settled failure. Reading an old
-- snapshot again doesn't advance the business source's timestamp.
CREATE OR REPLACE VIEW metrics_pub.release_health AS
SELECT active.workspace_slug, active.dataset_slug, active.release_id, r.covered_from,
       r.covered_to, r.data_as_of,
       CASE
           WHEN active.resume_release_id IS NOT NULL THEN 'RELEASE_PINNED'
           WHEN settled.status IN ('FAILED', 'INTERRUPTED') THEN 'REFRESH_FAILED'
           WHEN r.data_as_of < CURRENT_TIMESTAMP - interval '90 minutes' THEN 'SOURCE_LAG'
       END AS stale_reason
FROM metrics_pub.active_release AS active
JOIN metrics_pub.release r ON r.id = active.release_id
LEFT JOIN LATERAL (
    SELECT status FROM metrics_pub.pipeline_run
    WHERE workspace_slug = active.workspace_slug AND dataset_slug = active.dataset_slug
      AND status <> 'RUNNING'
    ORDER BY id DESC LIMIT 1
) AS settled ON true;

CREATE OR REPLACE VIEW metrics_pub.pipeline_run_summary AS
SELECT id, workspace_slug, dataset_slug, scheduled_for, attempt, status, phase, started_at,
       finished_at, release_id,
       CASE
           WHEN status = 'INTERRUPTED' THEN 'WORKER_INTERRUPTED'
           WHEN status = 'FAILED' THEN COALESCE(diagnostic_code, CASE phase
               WHEN 'extract' THEN 'EXTRACT_FAILED'
               WHEN 'build' THEN 'BUILD_FAILED'
               WHEN 'publish' THEN 'PUBLISH_FAILED'
           END)
       END AS diagnostic_code,
       batch.mode AS sync_mode, batch.input_rows, batch.lower_revision::text, batch.upper_revision::text,
       EXISTS (SELECT 1 FROM metrics_pub.quality_result WHERE run_id = pipeline_run.id) AS has_quality_results,
       backfill_id
FROM metrics_pub.pipeline_run
LEFT JOIN metrics_pub.ingest_batch AS batch USING (workspace_slug, dataset_slug, ingest_digest);

GRANT SELECT ON metrics_pub.pipeline_run_summary, metrics_pub.quality_summary,
    metrics_pub.release_health TO warehouse_reader;

CREATE TABLE IF NOT EXISTS metrics_pub.flow_event (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id bigint NOT NULL REFERENCES metrics_pub.pipeline_run(id) ON DELETE CASCADE,
    at_time timestamptz NOT NULL DEFAULT clock_timestamp(),
    revision bigint NOT NULL,
    node_name text NOT NULL,
    kind text NOT NULL,
    actual bigint,
    threshold bigint,
    passed boolean NOT NULL
);
CREATE INDEX IF NOT EXISTS flow_events_by_batch ON metrics_pub.flow_event(run_id,id);
GRANT SELECT ON metrics_pub.flow_event TO warehouse_reader;

CREATE SCHEMA IF NOT EXISTS intake_stage;
CREATE TABLE IF NOT EXISTS intake_stage.receipt (
    request_key uuid PRIMARY KEY,
    row_count bigint NOT NULL
);

-- The reporting pool can read finished snapshot tables, never worker receipts.
GRANT USAGE ON SCHEMA intake_stage TO warehouse_reader;
SELECT format('GRANT SELECT ON intake_stage.%I TO warehouse_reader', tablename)
FROM pg_tables WHERE schemaname='intake_stage' AND tablename ~ '^snapshot_[0-9a-f]{32}$'
\gexec

-- Shared, invoker-rights parser for preview and execution. Never run submitted text.
CREATE OR REPLACE FUNCTION metrics_pub.flow_scalar(batch bigint, statement_text text)
RETURNS bigint LANGUAGE plpgsql STABLE AS $$
DECLARE
    stmt text;
    predicate text[];
    value bigint;
BEGIN
    IF length(statement_text)>500 THEN RETURN NULL; END IF;
    stmt := regexp_replace(upper(btrim(regexp_replace(statement_text, '\s+', ' ', 'g'))), ' *;$', '');
    predicate := regexp_match(stmt,
        $rx$^SELECT COUNT *\( *\* *\) FROM QUALITY_RESULTS(?: WHERE OUTCOME *(=|<>) *'(PASS|FAIL|ERROR|SKIPPED)')?\Z$rx$);
    IF predicate IS NOT NULL THEN
        SELECT count(*) INTO value FROM metrics_pub.quality_summary
        WHERE batch_id=batch AND (predicate[1] IS NULL
            OR (predicate[1]='=' AND outcome=predicate[2])
            OR (predicate[1]='<>' AND outcome<>predicate[2]));
    ELSIF stmt ~ '^SELECT SUM *\( *FAILURES *\) FROM QUALITY_RESULTS$' THEN
        SELECT coalesce(sum(failures),0) INTO value FROM metrics_pub.quality_summary WHERE batch_id=batch;
    ELSIF stmt ~ '^SELECT COUNT *\( *DISTINCT METRIC_ID *\) FROM METRIC_LINEAGE$' THEN
        SELECT count(DISTINCT metric_id) INTO value FROM metrics_pub.metric_lineage WHERE run_id=batch;
    ELSIF stmt ~ '^SELECT COUNT *\( *DISTINCT SOURCE_TABLE *\) FROM METRIC_LINEAGE$' THEN
        SELECT count(DISTINCT source_table) INTO value FROM metrics_pub.metric_lineage WHERE run_id=batch;
    END IF;
    RETURN value;
END
$$;

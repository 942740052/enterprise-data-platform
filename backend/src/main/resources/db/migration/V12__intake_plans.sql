-- Keep existing registrations bound to the original trade source and column contract.
ALTER TABLE intake_connection
    DROP CONSTRAINT intake_connection_profile_check,
    ADD CHECK (profile ~ '^[a-z][a-z0-9_-]{0,62}$'),
    ADD COLUMN profile_hash text NOT NULL DEFAULT '6dc5642488a2fe7e61564430ed00b438f5f5fbc6deaa57a076c7dd39b53792ee'
        CHECK (profile_hash ~ '^[a-f0-9]{64}$'),
    ADD COLUMN revision bigint NOT NULL DEFAULT 1;
ALTER TABLE intake_connection ALTER COLUMN profile_hash DROP DEFAULT;

CREATE TABLE intake_plan (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    request_key uuid NOT NULL UNIQUE,
    name text NOT NULL UNIQUE CHECK (length(btrim(name)) BETWEEN 1 AND 50),
    connection_id bigint NOT NULL REFERENCES intake_connection(id),
    source_table text NOT NULL CHECK (source_table ~ '^[a-z][a-z0-9_]{0,62}$'),
    mapping jsonb NOT NULL CHECK (jsonb_typeof(mapping) = 'object' AND mapping <> '{}'::jsonb),
    interval_hours integer NOT NULL CHECK (interval_hours IN (0,1,6,24)),
    enabled boolean NOT NULL DEFAULT true,
    revision bigint NOT NULL DEFAULT 1,
    next_run_at timestamptz,
    created_by bigint NOT NULL REFERENCES principal(id),
    -- An explicit re-enable transfers responsibility to the operator who verified the connection.
    actor bigint NOT NULL REFERENCES principal(id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((enabled AND interval_hours > 0) = (next_run_at IS NOT NULL)),
    UNIQUE (id, connection_id)
);
CREATE INDEX intake_due ON intake_plan(next_run_at, id) WHERE enabled AND next_run_at IS NOT NULL;
CREATE INDEX intake_by_connection ON intake_plan(connection_id);

ALTER TABLE intake_job
    DROP CONSTRAINT intake_job_source_table_check,
    ADD CHECK (source_table ~ '^[a-z][a-z0-9_]{0,62}$'),
    ADD COLUMN connection_revision bigint NOT NULL DEFAULT 1,
    ADD COLUMN plan_id bigint,
    ADD COLUMN plan_revision bigint,
    ADD COLUMN scheduled_for timestamptz,
    ADD FOREIGN KEY (plan_id, connection_id) REFERENCES intake_plan(id, connection_id),
    ADD CHECK ((plan_id IS NULL) = (plan_revision IS NULL)),
    ADD CHECK (scheduled_for IS NULL OR plan_id IS NOT NULL);
CREATE UNIQUE INDEX intake_one_pending ON intake_job(plan_id) WHERE status='QUEUED' AND plan_id IS NOT NULL;
CREATE UNIQUE INDEX intake_per_slot ON intake_job(plan_id,scheduled_for) WHERE scheduled_for IS NOT NULL;
CREATE INDEX intake_latest ON intake_job(plan_id,id DESC) WHERE plan_id IS NOT NULL;

-- A fast pause followed by a resume must not authorize a previously queued job.
CREATE OR REPLACE VIEW intake_dispatch AS
SELECT j.id, j.source_table, j.mapping, j.request_key,
       c.enabled AND c.revision=j.connection_revision AS enabled,
       EXISTS (SELECT 1 FROM intake_operators u WHERE u.actor=j.actor)
           AND (j.plan_id IS NULL OR EXISTS (SELECT 1 FROM intake_operators u WHERE u.actor=p.actor)) AS authorized,
       c.profile, (j.plan_id IS NULL OR (p.enabled AND p.revision=j.plan_revision)) AS plan_enabled,
       c.profile_hash
FROM intake_job j JOIN intake_connection c ON c.id=j.connection_id
LEFT JOIN intake_plan p ON p.id=j.plan_id
WHERE j.status='QUEUED';

-- A revoked grant must pause plans even if it is restored between worker polls.
CREATE FUNCTION pause_intake_on_revoke() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM workspace WHERE id=OLD.workspace_id AND slug='retail') THEN
        UPDATE intake_plan SET enabled=false, revision=revision+1, next_run_at=NULL
        WHERE enabled AND actor=OLD.principal_id;
    END IF;
    RETURN OLD;
END
$$;
CREATE TRIGGER pause_on_release_revoke AFTER DELETE ON release_operator
    FOR EACH ROW EXECUTE FUNCTION pause_intake_on_revoke();
CREATE TRIGGER pause_on_admin_revoke AFTER DELETE ON access_admin
    FOR EACH ROW EXECUTE FUNCTION pause_intake_on_revoke();

-- No general INSERT or plan editing rights for the worker. Use database time,
-- coalesce missed slots and advance the cursor only in the same transaction as the job.
CREATE FUNCTION enqueue_intake_plans() RETURNS integer
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $$
DECLARE
    plan intake_plan%ROWTYPE;
    connection_version bigint;
    slot timestamptz;
    period interval;
    enqueued integer := 0;
BEGIN
    FOR plan IN
        SELECT p.* FROM intake_plan p
        WHERE p.enabled AND p.next_run_at <= statement_timestamp()
          AND NOT EXISTS (SELECT 1 FROM intake_job j WHERE j.plan_id=p.id AND j.status='QUEUED')
        ORDER BY p.next_run_at,p.id LIMIT 32 FOR NO KEY UPDATE SKIP LOCKED
    LOOP
        SELECT revision INTO connection_version FROM intake_connection
        WHERE id=plan.connection_id AND enabled;
        IF connection_version IS NULL OR NOT EXISTS (SELECT 1 FROM intake_operators WHERE actor=plan.actor) THEN
            UPDATE intake_plan SET enabled=false, revision=revision+1, next_run_at=NULL WHERE id=plan.id;
            CONTINUE;
        END IF;
        period := make_interval(hours => plan.interval_hours);
        slot := date_bin(period, statement_timestamp(), plan.next_run_at);
        INSERT INTO intake_job(request_key, connection_id, connection_revision, actor, source_table, mapping,
                               plan_id, plan_revision, scheduled_for)
        VALUES (gen_random_uuid(), plan.connection_id, connection_version, plan.actor, plan.source_table,
                plan.mapping, plan.id, plan.revision, slot)
        ON CONFLICT DO NOTHING;
        IF FOUND THEN
            UPDATE intake_plan SET next_run_at=slot+period WHERE id=plan.id;
            enqueued := enqueued + 1;
        END IF;
    END LOOP;
    RETURN enqueued;
END
$$;
REVOKE ALL ON FUNCTION enqueue_intake_plans() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION enqueue_intake_plans() TO release_worker;

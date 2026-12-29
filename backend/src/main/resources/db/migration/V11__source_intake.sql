CREATE TABLE intake_connection (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL UNIQUE CHECK (length(btrim(name)) BETWEEN 1 AND 50),
    profile text NOT NULL CHECK (profile = 'retail-trade'),
    enabled boolean NOT NULL DEFAULT true,
    actor bigint NOT NULL REFERENCES principal(id),
    changed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE TABLE intake_job (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    request_key uuid NOT NULL UNIQUE,
    connection_id bigint NOT NULL REFERENCES intake_connection(id),
    actor bigint NOT NULL REFERENCES principal(id),
    source_table text NOT NULL CHECK (source_table IN ('payments','refunds')),
    mapping jsonb NOT NULL,
    status text NOT NULL DEFAULT 'QUEUED' CHECK (status IN ('QUEUED','SUCCEEDED','FAILED')),
    row_count bigint,
    error_code text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished_at timestamptz
);
CREATE INDEX intake_pending ON intake_job(id) WHERE status='QUEUED';

CREATE VIEW intake_operators AS
SELECT p.id AS actor, p.issuer, p.subject FROM principal p
JOIN access_admin a ON a.principal_id=p.id
JOIN release_operator o ON o.principal_id=p.id AND o.workspace_id=a.workspace_id
JOIN workspace w ON w.id=a.workspace_id
WHERE w.slug='retail' AND NOT p.service_account;

CREATE VIEW intake_dispatch AS
SELECT j.id,j.source_table,j.mapping,j.request_key,c.enabled,
       EXISTS (SELECT 1 FROM intake_operators u WHERE u.actor=j.actor) AS authorized
FROM intake_job j JOIN intake_connection c ON c.id=j.connection_id
WHERE j.status='QUEUED' AND c.profile='retail-trade';
GRANT SELECT ON intake_dispatch TO release_worker;
GRANT SELECT (id,status), UPDATE (status,row_count,error_code,finished_at) ON intake_job TO release_worker;

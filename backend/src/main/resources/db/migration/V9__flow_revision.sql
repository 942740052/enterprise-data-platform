CREATE TABLE flow_revision (
    dataset_id bigint NOT NULL REFERENCES metric_dataset(id),
    revision bigint NOT NULL CHECK (revision > 0),
    actor_id bigint NOT NULL REFERENCES principal(id),
    draft text NOT NULL,
    applied boolean NOT NULL,
    hours integer NOT NULL CHECK (hours IN (0,1,6,12,24)),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (dataset_id, revision)
);

CREATE VIEW flow_schedule AS
SELECT DISTINCT ON (d.id) w.slug AS workspace, d.slug AS dataset, f.hours
FROM flow_revision f JOIN metric_dataset d ON d.id=f.dataset_id
JOIN workspace w ON w.id=d.workspace_id
WHERE f.applied ORDER BY d.id, f.revision DESC;
GRANT SELECT ON flow_schedule TO warehouse_writer;

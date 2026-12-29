ALTER TABLE flow_revision ADD COLUMN plan jsonb;
CREATE OR REPLACE VIEW flow_schedule AS
SELECT DISTINCT ON (d.id) w.slug AS workspace, d.slug AS dataset, f.hours, f.plan, f.revision
FROM flow_revision f JOIN metric_dataset d ON d.id=f.dataset_id
JOIN workspace w ON w.id=d.workspace_id
WHERE f.applied ORDER BY d.id, f.revision DESC;

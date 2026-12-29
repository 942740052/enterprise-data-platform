INSERT INTO principal (issuer, subject)
VALUES ('${demo_issuer}', '83939197-4116-40bb-b612-2214109fb700') ON CONFLICT DO NOTHING;

INSERT INTO workspace_member (principal_id, workspace_id)
SELECT p.id, w.id FROM principal p CROSS JOIN workspace w
WHERE p.issuer = '${demo_issuer}' AND p.subject = '83939197-4116-40bb-b612-2214109fb700'
  AND w.slug IN ('retail', 'techops') ON CONFLICT DO NOTHING;

INSERT INTO pipeline_operator (principal_id, workspace_id)
SELECT p.id, m.workspace_id FROM principal p JOIN workspace_member m ON m.principal_id = p.id
WHERE p.issuer = '${demo_issuer}' AND p.subject = '83939197-4116-40bb-b612-2214109fb700'
ON CONFLICT DO NOTHING;

INSERT INTO release_operator (principal_id, workspace_id)
SELECT p.id, m.workspace_id FROM principal p JOIN pipeline_operator m ON m.principal_id = p.id
WHERE p.issuer = '${demo_issuer}' AND p.subject = '83939197-4116-40bb-b612-2214109fb700'
ON CONFLICT DO NOTHING;

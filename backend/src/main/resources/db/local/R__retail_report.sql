-- This service identity exists only in the local Keycloak import.
INSERT INTO principal (issuer, subject)
VALUES ('${demo_issuer}', 'd939e72d-b86b-4a0d-a5fa-2c4cb1c935a5')
ON CONFLICT DO NOTHING;

INSERT INTO workspace_member (principal_id, workspace_id)
SELECT p.id, w.id FROM principal p CROSS JOIN workspace w
WHERE p.issuer = '${demo_issuer}' AND p.subject = 'd939e72d-b86b-4a0d-a5fa-2c4cb1c935a5'
  AND w.slug = 'retail'
ON CONFLICT DO NOTHING;

INSERT INTO metric_scope_grant (dataset_id, principal_id, scope_key)
SELECT d.id, p.id, 'A'
FROM principal p JOIN workspace_member m ON m.principal_id = p.id
JOIN workspace w ON w.id = m.workspace_id
JOIN metric_dataset d ON d.workspace_id = w.id
WHERE p.issuer = '${demo_issuer}' AND p.subject = 'd939e72d-b86b-4a0d-a5fa-2c4cb1c935a5'
  AND w.slug = 'retail' AND d.slug = 'trade_day'
ON CONFLICT DO NOTHING;

UPDATE principal p SET display_name = labels.username, service_account = labels.service
FROM (VALUES
    ('6fc7d753-4b71-41ce-bf47-a9eb969c109d', 'demo-owner', false),
    ('58875eec-23e9-4f22-b94c-c4b01c955e0a', 'demo-retail', false),
    ('83939197-4116-40bb-b612-2214109fb700', 'demo-reviewer', false),
    ('d939e72d-b86b-4a0d-a5fa-2c4cb1c935a5', 'local-retail-report', true)
) AS labels(subject, username, service)
WHERE p.issuer = '${demo_issuer}' AND p.subject = labels.subject;

INSERT INTO access_candidate (workspace_id, principal_id)
SELECT m.workspace_id, p.id FROM workspace_member m JOIN principal p ON p.id = m.principal_id
WHERE p.issuer = '${demo_issuer}' ON CONFLICT DO NOTHING;

INSERT INTO available_scope SELECT DISTINCT dataset_id, scope_key FROM metric_scope_grant ON CONFLICT DO NOTHING;

INSERT INTO access_admin (workspace_id, principal_id)
SELECT m.workspace_id, p.id FROM workspace_member m JOIN principal p ON p.id = m.principal_id
WHERE p.issuer = '${demo_issuer}' AND p.subject = '6fc7d753-4b71-41ce-bf47-a9eb969c109d'
ON CONFLICT DO NOTHING;

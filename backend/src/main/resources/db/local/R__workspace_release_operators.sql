INSERT INTO release_operator (principal_id, workspace_id)
SELECT ops.principal_id, ops.workspace_id
FROM pipeline_operator ops JOIN principal p ON p.id = ops.principal_id
WHERE p.issuer = '${demo_issuer}' AND p.subject = '6fc7d753-4b71-41ce-bf47-a9eb969c109d'
ON CONFLICT DO NOTHING;

INSERT INTO pipeline_operator (principal_id, workspace_id)
SELECT principal.id, member.workspace_id
FROM principal
JOIN workspace_member AS member ON member.principal_id = principal.id
WHERE principal.issuer = '${demo_issuer}'
    AND principal.subject = '6fc7d753-4b71-41ce-bf47-a9eb969c109d'
ON CONFLICT DO NOTHING;

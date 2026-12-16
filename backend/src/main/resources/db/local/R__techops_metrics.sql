INSERT INTO metric_dataset (workspace_id, domain_id, slug, name, scope_dimension, scope_label)
SELECT workspace.id, domain.id, 'ticket_day', 'IT 工单指标', 'team_id', '团队'
FROM business_domain AS domain
JOIN workspace ON workspace.id = domain.workspace_id
WHERE workspace.slug = 'techops' AND domain.slug = 'service_desk'
ON CONFLICT (workspace_id, slug) DO NOTHING;

INSERT INTO metric_definition (dataset_id, metric_id, name, unit, aggregation, position)
SELECT dataset.id, configured.*
FROM metric_dataset AS dataset
JOIN workspace ON workspace.id = dataset.workspace_id
CROSS JOIN (VALUES
    ('tickets_created@1', '创建工单数', '单', 'DISTINCT', 1),
    ('tickets_resolved@1', '解决工单数', '单', 'DISTINCT', 2),
    ('avg_resolution_minutes@1', '平均解决时长', '分钟', 'AVG_MINUTES', 3)
) AS configured(metric_id, name, unit, aggregation, position)
WHERE workspace.slug = 'techops' AND dataset.slug = 'ticket_day'
ON CONFLICT (dataset_id, metric_id) DO NOTHING;

INSERT INTO metric_scope_grant (dataset_id, principal_id, scope_key)
SELECT dataset.id, principal.id, allowed.scope_key
FROM metric_dataset AS dataset
JOIN workspace ON workspace.id = dataset.workspace_id
JOIN workspace_member AS member ON member.workspace_id = workspace.id
JOIN principal ON principal.id = member.principal_id
CROSS JOIN (VALUES ('X'), ('Y')) AS allowed(scope_key)
WHERE workspace.slug = 'techops' AND dataset.slug = 'ticket_day'
    AND principal.subject = '6fc7d753-4b71-41ce-bf47-a9eb969c109d'
    AND principal.issuer = '${demo_issuer}'
ON CONFLICT DO NOTHING;

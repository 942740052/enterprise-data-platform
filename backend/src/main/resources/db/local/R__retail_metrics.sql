INSERT INTO metric_dataset (workspace_id, domain_id, slug, name, scope_dimension, scope_label)
SELECT workspace.id, business_domain.id, 'trade_day', '零售经营指标', 'store_id', '门店'
FROM business_domain
JOIN workspace ON workspace.id = business_domain.workspace_id
WHERE workspace.slug = 'retail' AND business_domain.slug = 'trade'
ON CONFLICT (workspace_id, slug) DO NOTHING;

INSERT INTO metric_definition (dataset_id, metric_id, name, unit, aggregation, position)
SELECT dataset.id, configured.*
FROM metric_dataset AS dataset
JOIN business_domain AS domain ON domain.id = dataset.domain_id
JOIN workspace ON workspace.id = domain.workspace_id
CROSS JOIN (VALUES
    ('paid_amount@1', '实付额', 'CNY', 'MONEY', 1),
    ('refund_amount@1', '退款额', 'CNY', 'MONEY', 2),
    ('net_receipts@1', '净收款', 'CNY', 'MONEY', 3),
    ('paid_order_count@1', '支付订单数', '单', 'DISTINCT', 4)
) AS configured(metric_id, name, unit, aggregation, position)
WHERE workspace.slug = 'retail' AND domain.slug = 'trade' AND dataset.slug = 'trade_day'
ON CONFLICT (dataset_id, metric_id) DO NOTHING;

INSERT INTO metric_scope_grant (dataset_id, principal_id, scope_key)
SELECT dataset.id, principal.id, allowed.scope_key
FROM metric_dataset AS dataset
JOIN business_domain AS domain ON domain.id = dataset.domain_id
JOIN workspace ON workspace.id = domain.workspace_id
JOIN workspace_member AS member ON member.workspace_id = workspace.id
JOIN principal ON principal.id = member.principal_id
JOIN (VALUES
    ('6fc7d753-4b71-41ce-bf47-a9eb969c109d', 'A'),
    ('6fc7d753-4b71-41ce-bf47-a9eb969c109d', 'B'),
    ('58875eec-23e9-4f22-b94c-c4b01c955e0a', 'A')
) AS allowed(subject, scope_key) ON allowed.subject = principal.subject
WHERE workspace.slug = 'retail'
    AND domain.slug = 'trade'
    AND dataset.slug = 'trade_day'
    AND principal.issuer = '${demo_issuer}'
ON CONFLICT DO NOTHING;

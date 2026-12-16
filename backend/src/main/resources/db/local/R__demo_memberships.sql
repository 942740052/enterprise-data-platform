INSERT INTO workspace (slug, name, description)
VALUES ('retail', '零售经营', '交易、支付与退款数据'),
       ('techops', '技术运营', 'IT 服务台与工单数据')
ON CONFLICT (slug) DO NOTHING;

INSERT INTO business_domain (workspace_id, slug, name)
SELECT id, 'trade', '交易' FROM workspace WHERE slug = 'retail'
UNION ALL
SELECT id, 'service_desk', '服务台' FROM workspace WHERE slug = 'techops'
ON CONFLICT (workspace_id, slug) DO NOTHING;

INSERT INTO principal (issuer, subject)
VALUES ('${demo_issuer}', '6fc7d753-4b71-41ce-bf47-a9eb969c109d'),
       ('${demo_issuer}', '58875eec-23e9-4f22-b94c-c4b01c955e0a')
ON CONFLICT (issuer, subject) DO NOTHING;

INSERT INTO workspace_member (principal_id, workspace_id)
SELECT principal.id, workspace.id
FROM principal
JOIN workspace ON
    principal.subject = '6fc7d753-4b71-41ce-bf47-a9eb969c109d'
    OR (principal.subject = '58875eec-23e9-4f22-b94c-c4b01c955e0a' AND workspace.slug = 'retail')
WHERE principal.issuer = '${demo_issuer}'
ON CONFLICT DO NOTHING;

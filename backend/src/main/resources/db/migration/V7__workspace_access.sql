ALTER TABLE principal ADD COLUMN display_name text;
ALTER TABLE principal ADD COLUMN service_account boolean NOT NULL DEFAULT false;
ALTER TABLE workspace ADD COLUMN access_revision bigint NOT NULL DEFAULT 0;

CREATE TABLE access_admin (
    workspace_id bigint NOT NULL,
    principal_id bigint NOT NULL,
    PRIMARY KEY (workspace_id, principal_id),
    FOREIGN KEY (principal_id, workspace_id) REFERENCES workspace_member (principal_id, workspace_id)
);

-- Keep the eligible directory and allowed values even after the last grant is removed.
CREATE TABLE access_candidate (
    workspace_id bigint REFERENCES workspace(id),
    principal_id bigint REFERENCES principal(id),
    PRIMARY KEY (workspace_id, principal_id)
);
CREATE TABLE available_scope (
    dataset_id bigint REFERENCES metric_dataset(id),
    scope_key text NOT NULL,
    PRIMARY KEY (dataset_id, scope_key)
);
INSERT INTO access_candidate SELECT workspace_id, principal_id FROM workspace_member;
INSERT INTO available_scope SELECT DISTINCT dataset_id, scope_key FROM metric_scope_grant;

CREATE TABLE access_audit (
    workspace_id bigint REFERENCES workspace(id),
    revision bigint NOT NULL,
    actor_id bigint NOT NULL REFERENCES principal(id),
    target_id bigint NOT NULL REFERENCES principal(id),
    permission text NOT NULL,
    dataset_slug text,
    scope_key text,
    granted boolean NOT NULL,
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 1 AND 500),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (workspace_id, revision),
    CHECK (actor_id <> target_id)
);

CREATE VIEW workspace_access AS
SELECT workspace_id, principal_id, 'MEMBER' AS permission, NULL::text AS dataset_slug, NULL::text AS scope_key
FROM workspace_member
UNION ALL SELECT workspace_id, principal_id, 'OPERATE', NULL, NULL FROM pipeline_operator
UNION ALL SELECT workspace_id, principal_id, 'RELEASE', NULL, NULL FROM release_operator
UNION ALL SELECT workspace_id, principal_id, 'ADMIN', NULL, NULL FROM access_admin
UNION ALL SELECT d.workspace_id, g.principal_id, 'SCOPE', d.slug, g.scope_key
FROM metric_scope_grant g JOIN metric_dataset d ON d.id = g.dataset_id;

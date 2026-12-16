ALTER TABLE business_domain ADD UNIQUE (workspace_id, id);

CREATE TABLE metric_dataset (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace_id bigint NOT NULL,
    domain_id bigint NOT NULL,
    slug text NOT NULL,
    name text NOT NULL,
    scope_dimension text NOT NULL,
    scope_label text NOT NULL,
    UNIQUE (workspace_id, slug),
    FOREIGN KEY (workspace_id, domain_id) REFERENCES business_domain (workspace_id, id)
);

CREATE TABLE metric_definition (
    dataset_id bigint NOT NULL REFERENCES metric_dataset (id),
    metric_id text NOT NULL,
    name text NOT NULL,
    unit text NOT NULL,
    aggregation text NOT NULL CHECK (aggregation IN ('MONEY', 'DISTINCT')),
    position integer NOT NULL,
    PRIMARY KEY (dataset_id, metric_id)
);

CREATE TABLE metric_scope_grant (
    dataset_id bigint NOT NULL REFERENCES metric_dataset (id),
    principal_id bigint NOT NULL REFERENCES principal (id),
    scope_key text NOT NULL,
    PRIMARY KEY (dataset_id, principal_id, scope_key)
);

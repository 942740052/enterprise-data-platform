CREATE TABLE workspace (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    slug text NOT NULL UNIQUE,
    name text NOT NULL,
    description text NOT NULL
);

CREATE TABLE business_domain (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    workspace_id bigint NOT NULL REFERENCES workspace (id),
    slug text NOT NULL,
    name text NOT NULL,
    UNIQUE (workspace_id, slug)
);

CREATE TABLE principal (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    issuer text NOT NULL,
    subject text NOT NULL,
    UNIQUE (issuer, subject)
);

CREATE TABLE workspace_member (
    principal_id bigint NOT NULL REFERENCES principal (id),
    workspace_id bigint NOT NULL REFERENCES workspace (id),
    PRIMARY KEY (principal_id, workspace_id)
);

CREATE TABLE pipeline_operator (
    principal_id bigint NOT NULL,
    workspace_id bigint NOT NULL,
    PRIMARY KEY (principal_id, workspace_id),
    FOREIGN KEY (principal_id, workspace_id)
        REFERENCES workspace_member (principal_id, workspace_id) ON DELETE CASCADE
);

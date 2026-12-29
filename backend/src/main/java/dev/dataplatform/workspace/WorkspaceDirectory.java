package dev.dataplatform.workspace;

import java.util.List;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.stereotype.Service;

@Service
public class WorkspaceDirectory {
    private final JdbcClient jdbc;

    WorkspaceDirectory(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    public List<Workspace> list(Jwt identity) {
        return jdbc.sql("""
                        SELECT workspace.slug, workspace.name, workspace.description,
                               (ops_grant.principal_id IS NOT NULL) AS can_view_pipeline_runs,
                               (release_grant.principal_id IS NOT NULL) AS can_manage_releases,
                               (admin_grant.principal_id IS NOT NULL) AS can_manage_access,
                               NOT principal.service_account AND EXISTS (
                                   SELECT 1 FROM metric_dataset d JOIN metric_scope_grant g ON g.dataset_id = d.id
                                   WHERE d.workspace_id = workspace.id AND g.principal_id = principal.id
                               ) AS can_query_sql
                        FROM principal
                        JOIN workspace_member AS member ON member.principal_id = principal.id
                        JOIN workspace ON workspace.id = member.workspace_id
                        LEFT JOIN access_admin AS admin_grant
                          ON admin_grant.principal_id = member.principal_id AND admin_grant.workspace_id = member.workspace_id
                        LEFT JOIN pipeline_operator AS ops_grant
                          ON ops_grant.principal_id = member.principal_id AND ops_grant.workspace_id = member.workspace_id
                        LEFT JOIN release_operator AS release_grant
                          ON release_grant.principal_id = member.principal_id AND release_grant.workspace_id = member.workspace_id
                        WHERE principal.issuer = :issuer AND principal.subject = :subject
                        ORDER BY workspace.slug
                        """)
                .param("issuer", identity.getIssuer().toString())
                .param("subject", identity.getSubject())
                .query(Workspace.class)
                .list();
    }

    public record Workspace(String slug, String name, String description, boolean canViewPipelineRuns,
                            boolean canManageReleases, boolean canManageAccess, boolean canQuerySql) {}
}

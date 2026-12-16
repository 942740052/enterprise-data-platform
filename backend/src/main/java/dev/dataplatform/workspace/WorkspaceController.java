package dev.dataplatform.workspace;

import java.util.List;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1")
class WorkspaceController {
    private final JdbcClient jdbc;

    WorkspaceController(JdbcClient jdbc) {
        this.jdbc = jdbc;
    }

    @GetMapping("/session")
    Session session(@AuthenticationPrincipal Jwt identity) {
        String username = identity.getClaimAsString("preferred_username");
        return new Session(username == null ? identity.getSubject() : username);
    }

    @GetMapping("/workspaces")
    List<Workspace> workspaces(@AuthenticationPrincipal Jwt identity) {
        return jdbc.sql("""
                        SELECT workspace.slug, workspace.name, workspace.description
                        FROM principal
                        JOIN workspace_member ON workspace_member.principal_id = principal.id
                        JOIN workspace ON workspace.id = workspace_member.workspace_id
                        WHERE principal.issuer = :issuer AND principal.subject = :subject
                        ORDER BY workspace.slug
                        """)
                .param("issuer", identity.getIssuer().toString())
                .param("subject", identity.getSubject())
                .query(Workspace.class)
                .list();
    }

    record Session(String username) {}
    record Workspace(String slug, String name, String description) {}
}

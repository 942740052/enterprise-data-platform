package dev.dataplatform.workspace;

import java.util.List;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1")
class WorkspaceController {
    private final WorkspaceDirectory directory;

    WorkspaceController(WorkspaceDirectory directory) {
        this.directory = directory;
    }

    @GetMapping("/session")
    Session session(@AuthenticationPrincipal Jwt identity) {
        String username = identity.getClaimAsString("preferred_username");
        return new Session(username == null ? identity.getSubject() : username);
    }

    @GetMapping("/workspaces")
    List<WorkspaceDirectory.Workspace> workspaces(@AuthenticationPrincipal Jwt identity) {
        return directory.list(identity);
    }

    record Session(String username) {}
}

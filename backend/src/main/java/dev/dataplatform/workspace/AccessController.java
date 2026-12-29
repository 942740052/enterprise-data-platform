package dev.dataplatform.workspace;

import java.time.OffsetDateTime;
import java.util.List;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

@RestController
@RequestMapping("/api/v1/access")
class AccessController {
    private final JdbcClient db;

    AccessController(JdbcClient db) {
        this.db = db;
    }

    enum Permission { MEMBER, OPERATE, RELEASE, ADMIN, SCOPE }
    record Space(long id, long accessRevision) {}
    record Person(long id, String name, boolean serviceAccount) {}
    record Scope(String dataset, String label, String scopeKey) {}
    record Grant(long principalId, Permission permission, String dataset, String scopeKey) {}
    record Event(long revision, String actor, String target, Permission permission, String dataset,
                 String scopeKey, boolean granted, String reason, OffsetDateTime occurredAt) {}
    record Directory(long revision, long actorId, List<Person> people, List<Scope> scopes,
                     List<Grant> grants, List<Event> history) {}
    record Change(Long revision, long targetId, Permission permission, String dataset, String scopeKey,
                  Boolean granted, String reason) {}

    private static ResponseStatusException denied() {
        return new ResponseStatusException(HttpStatus.FORBIDDEN);
    }

    private static ResponseStatusException conflict() {
        return new ResponseStatusException(HttpStatus.CONFLICT);
    }

    private long requireAdmin(Jwt jwt, long space) {
        return db.sql("""
                SELECT p.id FROM access_admin a JOIN principal p ON p.id = a.principal_id
                WHERE a.workspace_id = :space AND p.issuer = :issuer AND p.subject = :subject
                  AND NOT p.service_account
                """).param("space", space).param("issuer", jwt.getIssuer().toString())
                .param("subject", jwt.getSubject()).query(Long.class).optional().orElseThrow(AccessController::denied);
    }

    @GetMapping
    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public Directory read(@AuthenticationPrincipal Jwt jwt, @RequestParam String workspaceId) {
        Space space = db.sql("SELECT id, access_revision FROM workspace WHERE slug = :slug")
                .param("slug", workspaceId).query(Space.class).optional().orElseThrow(AccessController::denied);
        long actor = requireAdmin(jwt, space.id());
        var people = db.sql("""
                SELECT p.id, coalesce(p.display_name, p.subject) AS name, p.service_account
                FROM access_candidate c JOIN principal p ON p.id = c.principal_id
                WHERE c.workspace_id = :space AND p.issuer = :issuer ORDER BY p.service_account, name
                """).param("space", space.id()).param("issuer", jwt.getIssuer().toString()).query(Person.class).list();
        var scopes = db.sql("""
                SELECT d.slug AS dataset, d.scope_label AS label, s.scope_key
                FROM available_scope s JOIN metric_dataset d ON d.id = s.dataset_id
                WHERE d.workspace_id = :space ORDER BY d.slug, s.scope_key
                """).param("space", space.id()).query(Scope.class).list();
        var grants = db.sql("""
                SELECT g.principal_id, g.permission, g.dataset_slug AS dataset, g.scope_key
                FROM workspace_access g JOIN principal p ON p.id = g.principal_id
                WHERE g.workspace_id = :space AND p.issuer = :issuer ORDER BY g.principal_id, g.permission, g.scope_key
                """).param("space", space.id()).param("issuer", jwt.getIssuer().toString()).query(Grant.class).list();
        var history = db.sql("""
                SELECT a.revision, coalesce(p.display_name,p.subject) AS actor,
                       coalesce(t.display_name,t.subject) AS target, a.permission, a.dataset_slug AS dataset,
                       a.scope_key, a.granted, a.reason, a.occurred_at
                FROM access_audit a JOIN principal p ON p.id = a.actor_id JOIN principal t ON t.id = a.target_id
                WHERE a.workspace_id = :space ORDER BY a.revision DESC LIMIT 30
                """).param("space", space.id()).query(Event.class).list();
        return new Directory(space.accessRevision(), actor, people, scopes, grants, history);
    }

    @PostMapping
    @Transactional
    public long change(@AuthenticationPrincipal Jwt jwt, @RequestParam String workspaceId, @RequestBody Change cmd) {
        // Serialize edits per workspace. Recheck the actor after waiting for concurrent revocations.
        Space space = db.sql("SELECT id, access_revision FROM workspace WHERE slug = :slug FOR UPDATE")
                .param("slug", workspaceId).query(Space.class).optional().orElseThrow(AccessController::denied);
        long actor = requireAdmin(jwt, space.id());
        if (actor == cmd.targetId()) throw denied();
        Permission role = cmd.permission();
        if (role == null || cmd.granted() == null || cmd.revision() == null || cmd.reason() == null
                || cmd.reason().isBlank() || cmd.reason().length() > 500
                || (role == Permission.SCOPE ? cmd.dataset() == null || cmd.scopeKey() == null
                        : cmd.dataset() != null || cmd.scopeKey() != null)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        }
        if (space.accessRevision() != cmd.revision()) throw conflict();
        boolean service = db.sql("""
                SELECT p.service_account FROM access_candidate c JOIN principal p ON p.id = c.principal_id
                WHERE c.workspace_id = :space AND p.id = :target AND p.issuer = :issuer
                """).param("space", space.id()).param("target", cmd.targetId()).param("issuer", jwt.getIssuer().toString())
                .query(Boolean.class).optional().orElseThrow(AccessController::denied);
        if (service && cmd.granted() && role != Permission.SCOPE && role != Permission.MEMBER) throw denied();
        var roles = db.sql("""
                SELECT permission FROM workspace_access WHERE workspace_id = :space AND principal_id = :target
                """).param("space", space.id()).param("target", cmd.targetId()).query(String.class).list();
        if (role != Permission.MEMBER && !roles.contains("MEMBER")) throw conflict();
        if (role == Permission.RELEASE && cmd.granted() && !roles.contains("OPERATE")) throw conflict();
        if (role == Permission.OPERATE && !cmd.granted() && roles.contains("RELEASE")) throw conflict();
        if (role == Permission.MEMBER && !cmd.granted() && roles.size() != 1) throw conflict();
        // The caller is a different, still-authorized admin, so removing the last one is impossible.
        int changed;
        if (role == Permission.SCOPE) {
            long dataset = db.sql("""
                    SELECT d.id FROM metric_dataset d JOIN available_scope s ON d.id = s.dataset_id
                    WHERE d.workspace_id = :space AND d.slug = :dataset AND s.scope_key = :scope
                    """).param("space", space.id()).param("dataset", cmd.dataset()).param("scope", cmd.scopeKey())
                    .query(Long.class).optional().orElseThrow(AccessController::denied);
            changed = db.sql(cmd.granted()
                    ? "INSERT INTO metric_scope_grant (dataset_id, principal_id, scope_key) VALUES (:id,:target,:key) ON CONFLICT DO NOTHING"
                    : "DELETE FROM metric_scope_grant WHERE dataset_id=:id AND principal_id=:target AND scope_key=:key")
                    .param("id", dataset).param("target", cmd.targetId()).param("key", cmd.scopeKey()).update();
        } else {
            String table = switch (role) {
                case MEMBER -> "workspace_member";
                case OPERATE -> "pipeline_operator";
                case RELEASE -> "release_operator";
                case ADMIN -> "access_admin";
                case SCOPE -> throw new IllegalStateException();
            };
            changed = db.sql(cmd.granted()
                    ? "INSERT INTO " + table + " (workspace_id, principal_id) VALUES (:space,:target) ON CONFLICT DO NOTHING"
                    : "DELETE FROM " + table + " WHERE workspace_id=:space AND principal_id=:target")
                    .param("space", space.id()).param("target", cmd.targetId()).update();
        }
        if (changed != 1) throw conflict();
        long revision = db.sql("UPDATE workspace SET access_revision=access_revision+1 WHERE id=:space RETURNING access_revision")
                .param("space", space.id()).query(Long.class).single();
        db.sql("""
                INSERT INTO access_audit (workspace_id,revision,actor_id,target_id,permission,dataset_slug,scope_key,granted,reason)
                VALUES (:space,:revision,:actor,:target,:role,:dataset,:key,:granted,:reason)
                """).param("space", space.id()).param("revision", revision).param("actor", actor)
                .param("target", cmd.targetId()).param("role", role.name()).param("dataset", cmd.dataset())
                .param("key", cmd.scopeKey()).param("granted", cmd.granted()).param("reason", cmd.reason().strip()).update();
        return revision;
    }
}

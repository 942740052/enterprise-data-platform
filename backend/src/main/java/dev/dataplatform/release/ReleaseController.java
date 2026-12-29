package dev.dataplatform.release;

import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Objects;
import java.util.UUID;
import javax.sql.DataSource;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
@RequestMapping("/api/v1")
class ReleaseController {
    private final JdbcClient platform;
    private final JdbcClient warehouse;

    ReleaseController(JdbcClient platform, @Qualifier("warehouseDataSource") DataSource dataSource) {
        this.platform = platform;
        this.warehouse = JdbcClient.create(dataSource);
    }

    private Operator requireOperator(Jwt jwt, String workspace) {
        return platform.sql("""
                SELECT ro.principal_id, ro.workspace_id
                FROM release_operator ro JOIN workspace w ON w.id = ro.workspace_id
                JOIN principal p ON p.id = ro.principal_id
                WHERE w.slug = :workspace AND p.issuer = :issuer AND p.subject = :subject
                """)
                .param("workspace", workspace).param("issuer", jwt.getIssuer().toString())
                .param("subject", jwt.getSubject()).query(Operator.class).optional()
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.FORBIDDEN));
    }

    @GetMapping("/releases")
    ReleasePage releases(@AuthenticationPrincipal Jwt jwt, @RequestParam String workspaceId,
                         @RequestParam(required = false) Long before, @RequestParam(defaultValue = "20") int limit) {
        requireOperator(jwt, workspaceId);
        if (limit < 1 || limit > 100 || (before != null && before < 1)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        }
        List<Release> items = warehouse.sql("""
                SELECT c.dataset_slug AS dataset_id, c.release_id, c.batch_id, c.finished_at,
                       c.covered_from, c.covered_to, c.data_as_of, c.project_digest,
                       active.release_id AS active_release_id, active.revision, active.resume_release_id
                FROM metrics_pub.release_candidate c
                JOIN metrics_pub.active_release active USING (workspace_slug, dataset_slug)
                WHERE c.workspace_slug = :workspace
                  AND c.batch_id < COALESCE(CAST(:before AS bigint), 9223372036854775807)
                ORDER BY c.batch_id DESC LIMIT :rowCount
                """)
                .param("workspace", workspaceId).param("before", before).param("rowCount", limit + 1)
                .query(Release.class).list();
        if (items.size() <= limit) return new ReleasePage(items, null);
        return new ReleasePage(items.subList(0, limit), items.get(limit - 1).batchId());
    }

    private static final String OPERATIONS = """
            SELECT op.id AS operation_id, w.slug AS workspace_id, d.slug AS dataset_id, op.action,
                   op.actor_name, op.expected_release_id, op.expected_revision, op.target_release_id,
                   op.reason, op.status, op.error_code, op.created_at, op.finished_at
            FROM release_operation op
            JOIN workspace w ON w.id = op.workspace_id
            JOIN metric_dataset d ON d.id = op.dataset_id
            """;

    @GetMapping("/operations")
    List<Operation> operations(@AuthenticationPrincipal Jwt jwt, @RequestParam String workspaceId) {
        Operator operator = requireOperator(jwt, workspaceId);
        return platform.sql(OPERATIONS + """
                WHERE op.workspace_id = :workspace ORDER BY op.created_at DESC, op.id DESC LIMIT 20
                """).param("workspace", operator.workspaceId()).query(Operation.class).list();
    }

    @GetMapping("/operations/{operationId}")
    Operation operation(@AuthenticationPrincipal Jwt jwt, @RequestParam String workspaceId,
                        @PathVariable UUID operationId) {
        Operator operator = requireOperator(jwt, workspaceId);
        return lookup(operator.workspaceId(), operationId);
    }

    private Operation lookup(long workspace, UUID id) {
        return platform.sql(OPERATIONS + " WHERE op.workspace_id = :workspace AND op.id = :id")
                .param("workspace", workspace).param("id", id).query(Operation.class).optional()
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND));
    }

    @PostMapping("/datasets/{datasetId}/{action:rollback|resume}")
    @ResponseStatus(HttpStatus.ACCEPTED)
    @Transactional
    public Operation submit(@AuthenticationPrincipal Jwt jwt, @PathVariable String datasetId,
                            @PathVariable String action, @RequestHeader("Idempotency-Key") UUID key,
                            @RequestBody Command command) {
        Operator actor = requireOperator(jwt, command.workspaceId());
        if (command.reason() == null || command.reason().isBlank() || command.reason().length() > 500
                || command.expectedReleaseId() < 1 || command.expectedRevision() < 1 || command.targetReleaseId() < 1
                || command.expectedReleaseId() == command.targetReleaseId()) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        }
        String kind = action.equals("rollback") ? "ROLLBACK" : "RESUME";
        // Serialize retries from the same principal before inspecting the current warehouse version.
        platform.sql("SELECT id FROM principal WHERE id = :id FOR UPDATE")
                .param("id", actor.principalId()).query(Long.class).single();
        var previous = platform.sql(OPERATIONS + """
                WHERE op.principal_id = :actor AND op.action = :action AND op.idempotency_key = :key
                """).param("actor", actor.principalId()).param("action", kind).param("key", key)
                .query(Operation.class).optional();
        if (previous.isPresent()) {
            Operation prior = previous.get();
            if (!command.workspaceId().equals(prior.workspaceId()) || !datasetId.equals(prior.datasetId())
                    || !command.reason().strip().equals(prior.reason())
                    || command.expectedReleaseId() != prior.expectedReleaseId()
                    || command.expectedRevision() != prior.expectedRevision()
                    || command.targetReleaseId() != prior.targetReleaseId()) {
                throw new ResponseStatusException(HttpStatus.CONFLICT);
            }
            return prior;
        }
        long dataset = platform.sql("SELECT id FROM metric_dataset WHERE workspace_id = :workspace AND slug = :slug")
                .param("workspace", actor.workspaceId()).param("slug", datasetId).query(Long.class).optional()
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND));
        Active active = warehouse.sql("""
                SELECT a.release_id, a.revision, a.resume_release_id
                FROM metrics_pub.active_release a
                JOIN metrics_pub.release_candidate current_version USING (workspace_slug, dataset_slug, release_id)
                JOIN metrics_pub.release_candidate target USING (workspace_slug, dataset_slug)
                WHERE a.workspace_slug = :workspace AND a.dataset_slug = :dataset AND target.release_id = :target
                """).param("workspace", command.workspaceId()).param("dataset", datasetId)
                .param("target", command.targetReleaseId()).query(Active.class).optional()
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND));
        Long requiredResume = kind.equals("RESUME") ? command.targetReleaseId() : null;
        if (active.releaseId() != command.expectedReleaseId() || active.revision() != command.expectedRevision()
                || !Objects.equals(active.resumeReleaseId(), requiredResume)) {
            throw new ResponseStatusException(HttpStatus.CONFLICT);
        }
        UUID id = UUID.randomUUID();
        String username = jwt.getClaimAsString("preferred_username");
        platform.sql("""
                INSERT INTO release_operation
                    (id, workspace_id, dataset_id, principal_id, actor_name, action, idempotency_key,
                     expected_release_id, expected_revision, target_release_id, reason)
                VALUES (:id, :workspace, :dataset, :principal, :actorName, :kind, :key,
                        :expected, :revision, :target, :reason)
                """)
                .param("id", id).param("workspace", actor.workspaceId()).param("dataset", dataset)
                .param("principal", actor.principalId()).param("actorName", username == null ? jwt.getSubject() : username)
                .param("kind", kind).param("key", key).param("expected", command.expectedReleaseId())
                .param("revision", command.expectedRevision()).param("target", command.targetReleaseId())
                .param("reason", command.reason().strip()).update();
        return lookup(actor.workspaceId(), id);
    }

    record BackfillRequest(String workspaceId, long expectedReleaseId, long expectedRevision,
                           LocalDate dateFrom, LocalDate dateTo, String reason) {}
    record Backfill(UUID id, String workspaceId, String datasetId, String requesterName, String reviewerName,
                    long expectedReleaseId, long expectedRevision, LocalDate dateFrom, LocalDate dateTo,
                    String reason, String status, Long batchId, String errorCode, OffsetDateTime createdAt,
                    boolean canReview) {}

    private static final String BACKFILLS = """
            SELECT b.id, w.slug AS workspace_id, d.slug AS dataset_id, b.requester_name, b.reviewer_name,
                   b.expected_release_id, b.expected_revision, b.date_from, b.date_to, b.reason, b.status,
                   b.batch_id, b.error_code, b.created_at,
                   b.status = 'SUBMITTED' AND b.requester <> :actor AS can_review
            FROM backfill b JOIN workspace w ON w.id = b.workspace_id JOIN metric_dataset d ON d.id = b.dataset_id
            """;

    private JdbcClient.StatementSpec backfills(Operator actor, String condition) {
        return platform.sql(BACKFILLS + " WHERE b.workspace_id = :workspace " + condition)
                .param("actor", actor.principalId()).param("workspace", actor.workspaceId());
    }

    @GetMapping("/backfills")
    List<Backfill> history(@AuthenticationPrincipal Jwt jwt, @RequestParam String workspaceId) {
        return backfills(requireOperator(jwt, workspaceId),
                "ORDER BY b.created_at DESC, b.id DESC").query(Backfill.class).list();
    }

    private Backfill findBackfill(Operator actor, UUID id) {
        return backfills(actor, "AND b.id = :id").param("id", id).query(Backfill.class).optional()
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND));
    }

    private String actorName(Jwt jwt) {
        return Objects.requireNonNullElse(jwt.getClaimAsString("preferred_username"), jwt.getSubject());
    }

    @PostMapping("/datasets/{datasetId}/backfills")
    @ResponseStatus(HttpStatus.ACCEPTED)
    @Transactional
    public Backfill requestBackfill(@AuthenticationPrincipal Jwt jwt, @PathVariable String datasetId,
                                    @RequestHeader("Idempotency-Key") UUID key, @RequestBody BackfillRequest cmd) {
        Operator actor = requireOperator(jwt, cmd.workspaceId());
        if (cmd.dateFrom() == null || cmd.dateTo() == null || cmd.dateTo().isBefore(cmd.dateFrom())
                || cmd.reason() == null || cmd.reason().isBlank() || cmd.reason().length() > 500
                || cmd.expectedReleaseId() < 1 || cmd.expectedRevision() < 1) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        }
        platform.sql("SELECT id FROM principal WHERE id = :id FOR UPDATE")
                .param("id", actor.principalId()).query(Long.class).single();
        var prior = platform.sql(BACKFILLS + " WHERE b.requester = :actor AND b.request_key = :key")
                .param("actor", actor.principalId()).param("key", key).query(Backfill.class).optional();
        if (prior.isPresent()) {
            Backfill b = prior.get();
            if (!b.datasetId().equals(datasetId) || !b.workspaceId().equals(cmd.workspaceId())
                    || b.expectedReleaseId() != cmd.expectedReleaseId() || b.expectedRevision() != cmd.expectedRevision()
                    || !b.dateFrom().equals(cmd.dateFrom()) || !b.dateTo().equals(cmd.dateTo())
                    || !b.reason().equals(cmd.reason().strip())) {
                throw new ResponseStatusException(HttpStatus.CONFLICT);
            }
            return b;
        }
        long dataset = platform.sql("SELECT id FROM metric_dataset WHERE workspace_id = :workspace AND slug = :slug")
                .param("workspace", actor.workspaceId()).param("slug", datasetId).query(Long.class).optional()
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND));
        boolean valid = warehouse.sql("""
                SELECT EXISTS (SELECT FROM metrics_pub.active_release a
                  JOIN metrics_pub.release_candidate c USING (workspace_slug, dataset_slug, release_id)
                  WHERE a.workspace_slug = :workspace AND a.dataset_slug = :dataset AND a.release_id = :expected
                    AND a.revision = :revision AND a.resume_release_id IS NULL
                    AND c.covered_from <= :start AND c.covered_to >= :end)
                """).param("workspace", cmd.workspaceId()).param("dataset", datasetId)
                .param("expected", cmd.expectedReleaseId()).param("revision", cmd.expectedRevision())
                .param("start", cmd.dateFrom()).param("end", cmd.dateTo()).query(Boolean.class).single();
        if (!valid) throw new ResponseStatusException(HttpStatus.CONFLICT);
        UUID id = UUID.randomUUID();
        platform.sql("""
                INSERT INTO backfill (id, workspace_id, dataset_id, requester, requester_name, request_key,
                    expected_release_id, expected_revision, date_from, date_to, reason)
                VALUES (:id, :workspace, :dataset, :actor, :name, :key, :expected, :revision, :start, :end, :reason)
                """).param("id", id).param("workspace", actor.workspaceId()).param("dataset", dataset)
                .param("actor", actor.principalId()).param("name", actorName(jwt)).param("key", key)
                .param("expected", cmd.expectedReleaseId()).param("revision", cmd.expectedRevision())
                .param("start", cmd.dateFrom()).param("end", cmd.dateTo()).param("reason", cmd.reason().strip()).update();
        return findBackfill(actor, id);
    }

    @PostMapping("/backfills/{id}/{decision:approve|reject}")
    @Transactional
    public Backfill review(@AuthenticationPrincipal Jwt jwt, @RequestParam String workspaceId,
                           @PathVariable UUID id, @PathVariable String decision) {
        Operator actor = requireOperator(jwt, workspaceId);
        String status = decision.equals("approve") ? "APPROVED" : "REJECTED";
        int changed = platform.sql("""
                UPDATE backfill SET reviewer = :actor, reviewer_name = :name, status = :status
                WHERE workspace_id = :workspace AND id = :id AND requester <> :actor AND status = 'SUBMITTED'
                """).param("actor", actor.principalId()).param("name", actorName(jwt)).param("status", status)
                .param("workspace", actor.workspaceId()).param("id", id).update();
        Backfill result = findBackfill(actor, id);
        if (changed == 0) throw new ResponseStatusException(HttpStatus.CONFLICT);
        return result;
    }

    private record Operator(long principalId, long workspaceId) {}
    private record Active(long releaseId, long revision, Long resumeReleaseId) {}
    record Release(String datasetId, long releaseId, long batchId, OffsetDateTime finishedAt,
                   LocalDate coveredFrom, LocalDate coveredTo, OffsetDateTime dataAsOf, String projectDigest,
                   long activeReleaseId, long revision, Long resumeReleaseId) {}
    record ReleasePage(List<Release> releases, Long nextBefore) {}
    record Command(String workspaceId, long expectedReleaseId, long expectedRevision, long targetReleaseId,
                   String reason) {}
    record Operation(UUID operationId, String workspaceId, String datasetId, String action, String actorName,
                     long expectedReleaseId, long expectedRevision, long targetReleaseId, String reason,
                     String status, String errorCode, OffsetDateTime createdAt, OffsetDateTime finishedAt) {}
}

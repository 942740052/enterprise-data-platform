package dev.dataplatform.pipeline;

import dev.dataplatform.workspace.WorkspaceDirectory;
import java.time.OffsetDateTime;
import java.util.List;
import javax.sql.DataSource;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
@RequestMapping("/api/v1")
class PipelineRunController {
    private final WorkspaceDirectory workspaces;
    private final JdbcClient warehouse;

    PipelineRunController(WorkspaceDirectory workspaces, @Qualifier("warehouseDataSource") DataSource dataSource) {
        this.workspaces = workspaces;
        this.warehouse = JdbcClient.create(dataSource);
    }

    @GetMapping("/pipeline-runs")
    Page list(
            @AuthenticationPrincipal Jwt identity,
            @RequestParam String workspaceId,
            @RequestParam(required = false) Status status,
            @RequestParam(required = false) Long before,
            @RequestParam(defaultValue = "20") int limit) {
        if (workspaces.list(identity).stream().noneMatch(
                workspace -> workspace.slug().equals(workspaceId) && workspace.canViewPipelineRuns())) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Workspace pipeline access required");
        }
        if (limit < 1 || limit > 100 || (before != null && before < 1)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid pipeline run page");
        }
        List<Run> runs = warehouse.sql("""
                        SELECT id AS batch_id, dataset_slug AS dataset_id, scheduled_for, attempt, status,
                               phase, started_at, finished_at, release_id, diagnostic_code,
                               sync_mode, input_rows, lower_revision, upper_revision
                        FROM metrics_pub.pipeline_run_summary
                        WHERE workspace_slug = :workspace AND status = COALESCE(CAST(:status AS text), status)
                          AND id < COALESCE(CAST(:before AS bigint), 9223372036854775807)
                        ORDER BY id DESC LIMIT :rowCount
                        """)
                .param("workspace", workspaceId)
                .param("status", status == null ? null : status.name())
                .param("before", before)
                .param("rowCount", limit + 1)
                .query(Run.class).list();
        if (runs.size() <= limit) return new Page(runs, null);
        return new Page(runs.subList(0, limit), runs.get(limit - 1).batchId());
    }

    enum Status { RUNNING, SUCCEEDED, FAILED, INTERRUPTED }

    record Run(long batchId, String datasetId, OffsetDateTime scheduledFor, int attempt, Status status,
               String phase, OffsetDateTime startedAt, OffsetDateTime finishedAt, Long releaseId,
               String diagnosticCode, String syncMode, Long inputRows, String lowerRevision,
               String upperRevision) {}

    record Page(List<Run> runs, Long nextBefore) {}
}

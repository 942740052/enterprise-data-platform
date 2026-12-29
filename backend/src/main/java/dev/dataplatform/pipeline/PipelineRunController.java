package dev.dataplatform.pipeline;

import dev.dataplatform.workspace.WorkspaceDirectory;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.UUID;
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

    record Asset(String datasetId, String metricId, String name, String unit, String definition,
                 String connector, String modelName, List<String> sources, long releaseId, long batchId,
                 OffsetDateTime dataAsOf, String staleReason, String projectDigest) {}

    @GetMapping("/assets")
    List<Asset> assets(@AuthenticationPrincipal Jwt identity, @RequestParam String workspaceId) {
        requireAccess(identity, workspaceId);
        return warehouse.sql("""
                SELECT c.dataset_slug, l.metric_id, l.metric_name, l.unit, l.definition, l.connector,
                       l.model_name, array_agg(l.source_table ORDER BY l.source_table) AS sources,
                       c.release_id, c.batch_id, c.data_as_of, h.stale_reason, c.project_digest
                FROM metrics_pub.release_health h
                JOIN metrics_pub.release_candidate c USING (workspace_slug, dataset_slug, release_id)
                JOIN metrics_pub.metric_lineage l ON l.run_id = c.batch_id
                WHERE c.workspace_slug = :workspace
                GROUP BY c.dataset_slug, l.metric_id, l.metric_name, l.unit, l.definition, l.connector,
                         l.model_name, c.release_id, c.batch_id, c.data_as_of, h.stale_reason, c.project_digest
                ORDER BY c.dataset_slug, l.metric_id
                """).param("workspace", workspaceId)
                .query((rs, i) -> new Asset(rs.getString("dataset_slug"), rs.getString("metric_id"),
                        rs.getString("metric_name"), rs.getString("unit"), rs.getString("definition"),
                        rs.getString("connector"), rs.getString("model_name"),
                        List.of((String[]) rs.getArray("sources").getArray()), rs.getLong("release_id"),
                        rs.getLong("batch_id"), rs.getObject("data_as_of", OffsetDateTime.class),
                        rs.getString("stale_reason"), rs.getString("project_digest"))).list();
    }

    record Event(OffsetDateTime atTime, long revision, String nodeName, String kind,
                 Long actual, Long threshold, boolean passed) {}

    @GetMapping("/flow/events")
    List<Event> events(@AuthenticationPrincipal Jwt identity, @RequestParam String workspaceId,
                       @RequestParam long batchId) {
        requireAccess(identity, workspaceId);
        if (batchId<1) throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        return warehouse.sql("""
                SELECT e.at_time, e.revision, e.node_name, e.kind, e.actual, e.threshold, e.passed
                FROM metrics_pub.flow_event e JOIN metrics_pub.pipeline_run_summary r ON r.id=e.run_id
                WHERE r.workspace_slug=:space AND e.run_id=:batch ORDER BY e.id
                """).param("space",workspaceId).param("batch",batchId).query(Event.class).list();
    }

    @GetMapping("/pipeline-runs")
    Page list(
            @AuthenticationPrincipal Jwt identity,
            @RequestParam String workspaceId,
            @RequestParam(required = false) Status status,
            @RequestParam(required = false) String datasetId,
            @RequestParam(required = false) Long batchId,
            @RequestParam(required = false) Long before,
            @RequestParam(defaultValue = "20") int limit) {
        requireAccess(identity, workspaceId, before, limit);
        if (batchId != null && batchId < 1) throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        List<Run> runs = warehouse.sql("""
                        SELECT id AS batch_id, dataset_slug AS dataset_id, scheduled_for, attempt, status,
                               phase, started_at, finished_at, release_id, diagnostic_code,
                               sync_mode, input_rows, lower_revision, upper_revision, has_quality_results, backfill_id
                        FROM metrics_pub.pipeline_run_summary
                        WHERE workspace_slug = :workspace AND status = COALESCE(CAST(:status AS text), status)
                          AND id = COALESCE(CAST(:batch AS bigint), id)
                          AND dataset_slug = COALESCE(CAST(:dataset AS text), dataset_slug)
                          AND id < COALESCE(CAST(:before AS bigint), 9223372036854775807)
                        ORDER BY id DESC LIMIT :rowCount
                        """)
                .param("workspace", workspaceId)
                .param("status", status == null ? null : status.name())
                .param("dataset", datasetId)
                .param("batch", batchId)
                .param("before", before)
                .param("rowCount", limit + 1)
                .query(Run.class).list();
        if (runs.size() <= limit) return new Page(runs, null);
        return new Page(runs.subList(0, limit), runs.get(limit - 1).batchId());
    }

    @GetMapping("/quality/results")
    QualityPage quality(
            @AuthenticationPrincipal Jwt identity,
            @RequestParam String workspaceId,
            @RequestParam(required = false) Long batchId,
            @RequestParam(defaultValue = "false") boolean onlyIssues,
            @RequestParam(required = false) Long before,
            @RequestParam(defaultValue = "20") int limit) {
        requireAccess(identity, workspaceId, before, limit);
        if (batchId != null && batchId < 1) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid batch ID");
        }
        // Page by whole runs. A failed run includes its successful and skipped checks as well.
        List<QualityRow> rows = warehouse.sql("""
                WITH selected AS (
                    SELECT DISTINCT batch_id FROM metrics_pub.quality_summary
                    WHERE workspace_slug = :workspace
                      AND batch_id = COALESCE(CAST(:batch AS bigint), batch_id)
                      AND batch_id < COALESCE(CAST(:before AS bigint), 9223372036854775807)
                      AND (NOT :issues OR outcome <> 'PASS')
                    ORDER BY batch_id DESC LIMIT :rowCount
                )
                SELECT batch_id, dataset_slug AS dataset_id, run_status, release_id, checked_at, project_digest,
                       rule_code, rule_name, guidance, outcome, failures
                FROM selected JOIN metrics_pub.quality_summary USING (batch_id)
                WHERE workspace_slug = :workspace
                ORDER BY batch_id DESC,
                         CASE outcome WHEN 'FAIL' THEN 1 WHEN 'ERROR' THEN 2 WHEN 'SKIPPED' THEN 3 ELSE 4 END,
                         rule_code
                """)
                .param("workspace", workspaceId)
                .param("batch", batchId)
                .param("before", before)
                .param("issues", onlyIssues)
                .param("rowCount", limit + 1)
                .query(QualityRow.class).list();
        var grouped = new LinkedHashMap<Long, QualityBatch>();
        for (QualityRow row : rows) {
            QualityBatch batch = grouped.computeIfAbsent(row.batchId(), id -> new QualityBatch(
                    id, row.datasetId(), row.runStatus(), row.releaseId(), row.checkedAt(), row.projectDigest(),
                    new ArrayList<>()));
            batch.checks().add(new RuleCheck(row.ruleCode(), row.ruleName(), row.guidance(),
                    row.outcome(), row.failures()));
        }
        List<QualityBatch> batches = List.copyOf(grouped.values());
        if (batches.size() <= limit) return new QualityPage(batches, null);
        return new QualityPage(batches.subList(0, limit), batches.get(limit - 1).batchId());
    }

    private void requireAccess(Jwt identity, String workspaceId, Long before, int limit) {
        requireAccess(identity, workspaceId);
        if (limit < 1 || limit > 100 || (before != null && before < 1)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid pipeline run page");
        }
    }

    private void requireAccess(Jwt identity, String workspaceId) {
        if (workspaces.list(identity).stream().noneMatch(
                workspace -> workspace.slug().equals(workspaceId) && workspace.canViewPipelineRuns())) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Workspace pipeline access required");
        }
    }

    enum Status { RUNNING, SUCCEEDED, FAILED, INTERRUPTED }

    record Run(long batchId, String datasetId, OffsetDateTime scheduledFor, int attempt, Status status,
               String phase, OffsetDateTime startedAt, OffsetDateTime finishedAt, Long releaseId,
               String diagnosticCode, String syncMode, Long inputRows, String lowerRevision,
               String upperRevision, boolean hasQualityResults, UUID backfillId) {}

    record Page(List<Run> runs, Long nextBefore) {}

    private record QualityRow(long batchId, String datasetId, String runStatus, Long releaseId,
                              OffsetDateTime checkedAt, String projectDigest, String ruleCode, String ruleName,
                              String guidance, String outcome, Long failures) {}
    record RuleCheck(String ruleCode, String ruleName, String guidance, String outcome, Long failures) {}
    record QualityBatch(long batchId, String datasetId, String runStatus, Long releaseId, OffsetDateTime checkedAt,
                        String projectDigest, List<RuleCheck> checks) {}
    record QualityPage(List<QualityBatch> batches, Long nextBefore) {}
}

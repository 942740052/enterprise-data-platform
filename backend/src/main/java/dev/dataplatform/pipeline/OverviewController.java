package dev.dataplatform.pipeline;

import dev.dataplatform.workspace.WorkspaceDirectory;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.function.Function;
import java.util.stream.Collectors;
import javax.sql.DataSource;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.jdbc.support.JdbcTransactionManager;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
class OverviewController {
    private final WorkspaceDirectory directory;
    private final JdbcClient platform;
    private final JdbcClient warehouse;
    private final TransactionTemplate snapshot;

    OverviewController(WorkspaceDirectory directory, JdbcClient platform,
                       @Qualifier("warehouseDataSource") DataSource source) {
        this.directory = directory;
        this.platform = platform;
        warehouse = JdbcClient.create(source);
        snapshot = new TransactionTemplate(new JdbcTransactionManager(source));
        snapshot.setReadOnly(true);
        snapshot.setIsolationLevel(TransactionDefinition.ISOLATION_REPEATABLE_READ);
    }

    record Dataset(String workspaceId, String datasetId, String name) {}
    record State(String workspaceId, String datasetId, String connector, long metricCount,
                 Long releaseId, Long publishedBatchId, OffsetDateTime dataAsOf, String staleReason,
                 long batchId, String status, String phase, OffsetDateTime startedAt,
                 long checks, long passed, String diagnosticCode) {}
    record Source(Dataset dataset, State state) {}
    record Batch(String workspaceId, String datasetId, long batchId, String status,
                 OffsetDateTime startedAt, OffsetDateTime finishedAt) {}
    record Overview(OffsetDateTime asOf, List<Source> sources, List<Batch> batches) {}

    @GetMapping("/api/v1/overview")
    Overview overview(@AuthenticationPrincipal Jwt jwt, @RequestParam(required = false) String workspaceId) {
        List<String> spaces = directory.list(jwt).stream()
                .filter(w -> w.canViewPipelineRuns() && (workspaceId == null || w.slug().equals(workspaceId)))
                .map(WorkspaceDirectory.Workspace::slug).toList();
        if (spaces.isEmpty()) throw new ResponseStatusException(HttpStatus.FORBIDDEN);
        var datasets = platform.sql("""
                SELECT w.slug AS workspace_id, d.slug AS dataset_id, d.name
                FROM metric_dataset d JOIN workspace w ON d.workspace_id = w.id
                WHERE w.slug IN (:spaces) ORDER BY w.slug, d.slug
                """).param("spaces", spaces).query(Dataset.class).list();
        return snapshot.execute(tx -> read(spaces, datasets));
    }

    private record Key(String workspace, String dataset) {}

    private Overview read(List<String> spaces, List<Dataset> datasets) {
        OffsetDateTime asOf = warehouse.sql("SELECT current_timestamp").query(OffsetDateTime.class).single();
        // One latest attempt per dataset. Its quality checks may differ from the active release.
        Map<Key, State> latest = warehouse.sql("""
                WITH recent AS (
                    SELECT DISTINCT ON (workspace_slug, dataset_slug) workspace_slug, dataset_slug,
                           id, status, phase, started_at, diagnostic_code
                    FROM metrics_pub.pipeline_run_summary WHERE workspace_slug IN (:spaces)
                    ORDER BY workspace_slug, dataset_slug, id DESC
                )
                SELECT r.workspace_slug AS workspace_id, r.dataset_slug AS dataset_id,
                       a.connector, a.metric_count, h.release_id, c.batch_id AS published_batch_id,
                       h.data_as_of, h.stale_reason, r.id AS batch_id, r.status, r.phase, r.started_at,
                       q.checks, q.passed, r.diagnostic_code
                FROM recent r
                LEFT JOIN metrics_pub.release_health h USING (workspace_slug, dataset_slug)
                LEFT JOIN metrics_pub.release_candidate c USING (workspace_slug, dataset_slug, release_id)
                CROSS JOIN LATERAL (
                    SELECT count(DISTINCT metric_id) AS metric_count, min(connector) AS connector
                    FROM metrics_pub.metric_lineage WHERE run_id = c.batch_id
                ) a
                CROSS JOIN LATERAL (
                    SELECT count(*) AS checks, count(*) FILTER (WHERE outcome = 'PASS') AS passed
                    FROM metrics_pub.quality_summary WHERE batch_id = r.id
                ) q
                """).param("spaces", spaces).query(State.class).list().stream()
                .collect(Collectors.toMap(s -> new Key(s.workspaceId(), s.datasetId()), Function.identity()));
        var sources = datasets.stream().map(d -> new Source(d, latest.get(new Key(d.workspaceId(), d.datasetId())))).toList();
        var batches = warehouse.sql("""
                SELECT workspace_slug AS workspace_id, dataset_slug AS dataset_id, id AS batch_id,
                       status, started_at, finished_at
                FROM metrics_pub.pipeline_run_summary WHERE workspace_slug IN (:spaces)
                ORDER BY id DESC LIMIT 24
                """).param("spaces", spaces).query(Batch.class).list();
        return new Overview(asOf, sources, batches);
    }
}

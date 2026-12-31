package dev.dataplatform.alerts;

import java.time.OffsetDateTime;
import java.util.HashMap;
import java.util.Map;
import javax.sql.DataSource;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

@Component
class AlertMonitor {
    private static final Logger log = LoggerFactory.getLogger(AlertMonitor.class);
    private final JdbcClient platform;
    private final JdbcClient warehouse;
    private final TransactionTemplate transaction;
    private final AlertNotifier notifier;

    AlertMonitor(JdbcClient platform, @Qualifier("warehouseDataSource") DataSource source,
                 PlatformTransactionManager manager, AlertNotifier notifier) {
        this.platform = platform;
        this.warehouse = JdbcClient.create(source);
        this.transaction = new TransactionTemplate(manager);
        this.notifier = notifier;
    }

    private enum Monitor { PIPELINE, INTAKE }
    private record Dataset(String workspace, String dataset) {}
    private record CatalogRow(long workspaceId, String workspace, String dataset, String name) {}
    private record Signal(String workspace, String dataset, String kind, long referenceId,
                          String diagnosticCode, OffsetDateTime dataAsOf) {}
    private record Key(long workspaceId, String kind, String resourceKey) {}
    private record Evidence(String label, long referenceId, String diagnosticCode, OffsetDateTime dataAsOf) {}
    private record Active(long id, long workspaceId, String kind, String resourceKey, String label,
                          long referenceId, String diagnosticCode, OffsetDateTime dataAsOf) {}

    @Scheduled(fixedDelay = 10000, initialDelay = 1000)
    void scan() {
        for (Monitor monitor : Monitor.values()) {
            try {
                transaction.executeWithoutResult(tx -> {
                    boolean acquired = platform.sql("""
                            SELECT pg_try_advisory_xact_lock(hashtextextended('platform/alerts/' || :name, 0))
                            """).param("name", monitor.name()).query(Boolean.class).single();
                    if (!acquired) return;
                    var observed = monitor == Monitor.INTAKE ? intake() : pipelines();
                    synchronize(monitor, observed);
                    platform.sql("""
                            INSERT INTO alert_scan (monitor,observed_at) VALUES (:name,clock_timestamp())
                            ON CONFLICT (monitor) DO UPDATE SET observed_at=excluded.observed_at
                            """).param("name", monitor.name()).update();
                });
            } catch (RuntimeException failure) {
                // Retain previous state on read errors. Keep scanning the independent monitor.
                log.warn("Alert scan {} rolled back ({})", monitor, failure.getClass().getSimpleName());
            }
        }
    }

    private Map<Key,Evidence> pipelines() {
        var catalog = new HashMap<Dataset,CatalogRow>();
        platform.sql("""
                SELECT w.id AS workspace_id,w.slug AS workspace,d.slug AS dataset,d.name
                FROM metric_dataset d JOIN workspace w ON w.id=d.workspace_id
                """).query(CatalogRow.class).list().forEach(row ->
                catalog.put(new Dataset(row.workspace(), row.dataset()), row));
        var observed = new HashMap<Key,Evidence>();
        if (catalog.isEmpty()) return observed;
        // Keep source age separate from a pinned version or a failed retry so one cannot
        // cause a false recovery for another. Only settled runs can close a failure.
        var signals = warehouse.sql("""
                WITH settled AS (
                    SELECT DISTINCT ON (workspace_slug,dataset_slug)
                           workspace_slug,dataset_slug,id,status,diagnostic_code
                    FROM metrics_pub.pipeline_run_summary WHERE status <> 'RUNNING'
                    ORDER BY workspace_slug,dataset_slug,id DESC
                )
                SELECT workspace_slug AS workspace,dataset_slug AS dataset,'PIPELINE_FAILED' AS kind,
                       id AS reference_id,diagnostic_code,NULL::timestamptz AS data_as_of
                FROM settled WHERE status IN ('FAILED','INTERRUPTED')
                UNION ALL
                SELECT workspace_slug,dataset_slug,'RELEASE_PINNED',release_id,NULL,data_as_of
                FROM metrics_pub.release_health WHERE stale_reason='RELEASE_PINNED'
                UNION ALL
                SELECT workspace_slug,dataset_slug,'SOURCE_LAG',release_id,NULL,data_as_of
                FROM metrics_pub.release_health WHERE data_as_of < CURRENT_TIMESTAMP - interval '90 minutes'
                """).query(Signal.class).list();
        for (var signal : signals) {
            var row = catalog.get(new Dataset(signal.workspace(), signal.dataset()));
            if (row != null) {
                observed.put(new Key(row.workspaceId(), signal.kind(), signal.dataset()),
                        new Evidence(row.name(), signal.referenceId(), signal.diagnosticCode(), signal.dataAsOf()));
            }
        }
        return observed;
    }

    private Map<Key,Evidence> intake() {
        var observed = new HashMap<Key,Evidence>();
        platform.sql("""
                WITH settled AS (
                    SELECT DISTINCT ON (connection_id,source_table,coalesce(plan_id,0))
                           id,connection_id,source_table,plan_id,status,error_code
                    FROM intake_job WHERE status <> 'QUEUED'
                    ORDER BY connection_id,source_table,coalesce(plan_id,0),id DESC
                ), uploads AS (
                    SELECT DISTINCT ON (j.actor,f.label) j.id
                    FROM intake_file f JOIN intake_job j ON j.id=f.job_id
                    WHERE j.status <> 'QUEUED'
                    ORDER BY j.actor,f.label,j.id DESC
                ), problems AS (
                    SELECT id,connection_id,source_table,plan_id,error_code,'INTAKE_FAILED' AS kind
                    FROM settled WHERE status='FAILED'
                    UNION ALL
                    SELECT id,connection_id,source_table,plan_id,NULL,'INTAKE_STALLED'
                    FROM intake_job WHERE status='QUEUED' AND created_at < CURRENT_TIMESTAMP - interval '15 minutes'
                )
                SELECT w.id AS workspace_id, j.kind,
                       CASE WHEN f.job_id IS NOT NULL THEN 'csv/' || c.actor || '/' || f.label
                            ELSE j.connection_id || '/' || j.source_table || '/' || coalesce(j.plan_id,0) END AS resource_key,
                       CASE WHEN f.job_id IS NOT NULL THEN f.label || ' / CSV'
                            ELSE c.name || ' / ' || j.source_table || coalesce(' · ' || p.name, '') END AS label,
                       j.id AS reference_id, j.error_code
                FROM problems j JOIN intake_connection c ON c.id=j.connection_id
                LEFT JOIN intake_plan p ON p.id=j.plan_id
                LEFT JOIN intake_file f ON f.job_id=j.id
                JOIN workspace w ON w.slug='retail'
                WHERE f.job_id IS NULL OR j.kind='INTAKE_STALLED' OR j.id IN (SELECT id FROM uploads)
                ORDER BY j.id
                """).query((rs,i) -> {
                    var key = new Key(rs.getLong("workspace_id"), rs.getString("kind"), rs.getString("resource_key"));
                    return Map.entry(key, new Evidence(rs.getString("label"), rs.getLong("reference_id"),
                            rs.getString("error_code"), null));
                }).list().forEach(item -> observed.put(item.getKey(), item.getValue()));
        return observed;
    }

    private void synchronize(Monitor monitor, Map<Key,Evidence> observed) {
        var existing = platform.sql("""
                SELECT id,workspace_id,kind,resource_key,label,reference_id,diagnostic_code,data_as_of
                FROM alert_incident WHERE resolved_at IS NULL
                AND (kind IN ('INTAKE_FAILED','INTAKE_STALLED'))=:intake
                """).param("intake", monitor == Monitor.INTAKE).query(Active.class).list();
        for (var incident : existing) {
            var next = observed.remove(new Key(incident.workspaceId(), incident.kind(), incident.resourceKey()));
            if (next == null) {
                platform.sql("UPDATE alert_incident SET resolved_at=clock_timestamp() WHERE id=:id")
                        .param("id", incident.id()).update();
                notifier.enqueue(incident.id(), "RESOLVED", incident.referenceId());
            } else if (!next.equals(new Evidence(incident.label(), incident.referenceId(),
                    incident.diagnosticCode(), incident.dataAsOf()))) {
                platform.sql("""
                        UPDATE alert_incident SET label=:label,reference_id=:ref,diagnostic_code=:code,data_as_of=:asOf
                        WHERE id=:id
                        """).param("id", incident.id()).param("label", next.label())
                        .param("ref", next.referenceId()).param("code", next.diagnosticCode())
                        .param("asOf", next.dataAsOf()).update();
            }
        }
        observed.forEach((key, evidence) -> {
            long id = platform.sql("""
                    INSERT INTO alert_incident(workspace_id,kind,resource_key,label,reference_id,diagnostic_code,data_as_of)
                    VALUES (:workspace,:kind,:key,:label,:ref,:code,:asOf) RETURNING id
                    """).param("workspace", key.workspaceId()).param("kind", key.kind())
                    .param("key", key.resourceKey()).param("label", evidence.label())
                    .param("ref", evidence.referenceId()).param("code", evidence.diagnosticCode())
                    .param("asOf", evidence.dataAsOf()).query(Long.class).single();
            notifier.enqueue(id, "OPENED", evidence.referenceId());
        });
    }
}

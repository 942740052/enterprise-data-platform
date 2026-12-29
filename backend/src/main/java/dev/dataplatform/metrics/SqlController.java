package dev.dataplatform.metrics;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.concurrent.Semaphore;
import javax.sql.DataSource;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.dao.QueryTimeoutException;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.jdbc.support.JdbcTransactionManager;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.TransactionTimedOutException;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

@RestController
@RequestMapping("/api/v1/sql")
class SqlController {
    private final JdbcClient platform;
    private final MetricService metrics;
    private final TransactionTemplate snapshot;
    private final Semaphore slots = new Semaphore(4);

    SqlController(JdbcClient platform, MetricService metrics, @Qualifier("warehouseDataSource") DataSource source) {
        this.platform = platform;
        this.metrics = metrics;
        snapshot = new TransactionTemplate(new JdbcTransactionManager(source));
        snapshot.setReadOnly(true);
        snapshot.setIsolationLevel(TransactionDefinition.ISOLATION_REPEATABLE_READ);
        snapshot.setTimeout(5);
    }

    record Request(String workspaceId, String sql) {}
    record Result(List<String> columns, List<List<Object>> rows, long releaseId, OffsetDateTime dataAsOf,
                  MetricService.Coverage coverage, long elapsedMs) {}
    record History(String sql, String datasetId, long releaseId, int rowCount, long elapsedMs, OffsetDateTime createdAt) {}

    private static final String AUTH = """
            FROM principal p JOIN workspace_member m ON m.principal_id = p.id
            JOIN workspace w ON w.id = m.workspace_id
            JOIN metric_dataset d ON d.workspace_id = w.id
            WHERE p.issuer = :issuer AND p.subject = :subject AND w.slug = :workspace
              AND NOT p.service_account
              AND EXISTS (SELECT 1 FROM metric_scope_grant g WHERE g.dataset_id = d.id AND g.principal_id = p.id)
            """;

    private JdbcClient.StatementSpec scoped(String sql, Jwt jwt, String space) {
        return platform.sql(sql).param("issuer", jwt.getIssuer().toString())
                .param("subject", jwt.getSubject()).param("workspace", space);
    }

    private void authorize(Jwt jwt, String space) {
        if (space == null || space.isBlank()) throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        if (!scoped("SELECT EXISTS (SELECT 1 " + AUTH + ")", jwt, space).query(Boolean.class).single())
            throw new ResponseStatusException(HttpStatus.FORBIDDEN);
    }

    @GetMapping("/history")
    List<History> history(@AuthenticationPrincipal Jwt jwt, @RequestParam String workspaceId) {
        authorize(jwt, workspaceId);
        return scoped("""
                SELECT h.statement_text AS sql, allowed.slug AS dataset_id, h.release_id, h.row_count,
                       h.elapsed_ms, h.created_at FROM query_history h
                JOIN (SELECT p.id AS actor, d.id AS dataset, d.slug
                """ + AUTH + """
                ) allowed ON allowed.actor = h.principal_id AND allowed.dataset = h.dataset_id
                ORDER BY h.id DESC LIMIT 20
                """, jwt, workspaceId).query(History.class).list();
    }

    @PostMapping("/query")
    Result run(@AuthenticationPrincipal Jwt jwt, @RequestBody Request request) {
        authorize(jwt, request.workspaceId());
        if (!slots.tryAcquire()) throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS);
        try {
            long start = System.nanoTime();
            DailySql sql = new DailySql(request.sql());
            var result = snapshot.execute(tx -> {
                var query = sql.parse(request.workspaceId(), metrics.catalog(jwt, request.workspaceId()));
                var data = metrics.query(jwt, query);
                if (data.releaseId() == null || data.coverage().status().equals("NOT_READY"))
                    throw new ResponseStatusException(HttpStatus.CONFLICT);
                return new Execution(query.datasetId(), data);
            });
            var rows = sql.rows(result.data());
            long elapsed = (System.nanoTime() - start) / 1_000_000;
            int saved = scoped("""
                    INSERT INTO query_history (principal_id, workspace_id, dataset_id, statement_text,
                                               release_id, row_count, elapsed_ms)
                    SELECT p.id, w.id, d.id, :statement, :release, :count, :elapsed
                    """ + AUTH + " AND d.slug = :dataset", jwt, request.workspaceId())
                    .param("statement", request.sql()).param("release", result.data().releaseId())
                    .param("count", rows.size()).param("elapsed", elapsed).param("dataset", result.dataset()).update();
            if (saved != 1) throw new ResponseStatusException(HttpStatus.FORBIDDEN);
            return new Result(sql.labels(), rows, result.data().releaseId(), result.data().dataAsOf(),
                    result.data().coverage(), elapsed);
        } catch (QueryTimeoutException | TransactionTimedOutException timeout) {
            throw new ResponseStatusException(HttpStatus.GATEWAY_TIMEOUT);
        } finally {
            slots.release();
        }
    }

    private record Execution(String dataset, MetricService.QueryResult data) {}
}

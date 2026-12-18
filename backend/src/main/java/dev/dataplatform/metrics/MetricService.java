package dev.dataplatform.metrics;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.function.Function;
import java.util.stream.Collectors;
import javax.sql.DataSource;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.jdbc.support.JdbcTransactionManager;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.stereotype.Service;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

@Service
class MetricService {
    private static final String ACCESSIBLE_DATASETS = """
            SELECT dataset.id, dataset.slug, dataset.name, dataset.scope_dimension, dataset.scope_label,
                   ARRAY_AGG(scope_grant.scope_key ORDER BY scope_grant.scope_key) AS scopes
            FROM workspace
            JOIN workspace_member AS member ON member.workspace_id = workspace.id
            JOIN principal ON principal.id = member.principal_id
            JOIN business_domain AS domain ON domain.workspace_id = workspace.id
            JOIN metric_dataset AS dataset ON dataset.domain_id = domain.id
            JOIN metric_scope_grant AS scope_grant
                ON scope_grant.dataset_id = dataset.id AND scope_grant.principal_id = principal.id
            WHERE workspace.slug = :workspace AND principal.issuer = :issuer AND principal.subject = :subject
            GROUP BY dataset.id
            ORDER BY dataset.slug
            """;

    private final JdbcClient platform;
    private final JdbcClient warehouse;
    private final TransactionTemplate readSnapshot;

    MetricService(JdbcClient platform, @Qualifier("warehouseDataSource") DataSource warehouseDataSource) {
        this.platform = platform;
        this.warehouse = JdbcClient.create(warehouseDataSource);
        this.readSnapshot = new TransactionTemplate(new JdbcTransactionManager(warehouseDataSource));
        this.readSnapshot.setReadOnly(true);
        this.readSnapshot.setIsolationLevel(TransactionDefinition.ISOLATION_REPEATABLE_READ);
    }

    List<CatalogEntry> catalog(Jwt identity, String workspaceId) {
        return datasets(identity, workspaceId).stream().map(dataset -> {
            Release release = activeRelease(workspaceId, dataset.slug());
            return new CatalogEntry(dataset.slug(), dataset.name(), dataset.scopeDimension(), dataset.scopeLabel(),
                    dataset.scopes(), definitions(dataset.id()).stream()
                            .map(definition -> new MetricInfo(definition.metricId(), definition.name(), definition.unit()))
                            .toList(),
                    release == null ? null : new DateRange(
                            release.coveredFrom().isAfter(release.coveredTo().minusDays(89))
                                    ? release.coveredFrom() : release.coveredTo().minusDays(89),
                            release.coveredTo()));
        }).toList();
    }

    QueryResult query(Jwt identity, QueryRequest request) {
        long days = validate(request);
        Dataset dataset = datasets(identity, request.workspaceId()).stream()
                .filter(candidate -> candidate.slug().equals(request.datasetId()))
                .findFirst()
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.FORBIDDEN, "Dataset access required"));
        List<String> scopes = selectScopes(dataset, request.filters());
        List<Definition> definitions = definitions(dataset.id()).stream()
                .filter(definition -> request.metrics().contains(definition.metricId()))
                .toList();
        if (definitions.size() != request.metrics().size()) {
            throw badRequest("Unknown or duplicate metric version");
        }

        return readSnapshot.execute(status -> readPublished(request, days, scopes, definitions));
    }

    private QueryResult readPublished(
            QueryRequest request, long days, List<String> scopes, List<Definition> definitions) {
        Release release = activeRelease(request.workspaceId(), request.datasetId());
        Map<LocalDate, Map<String, Object>> byDay = new LinkedHashMap<>();
        List<LocalDate> missingDates = new ArrayList<>();
        for (long index = 0; index < days; index++) {
            LocalDate date = request.dateRange().from().plusDays(index);
            if (release == null || date.isBefore(release.coveredFrom()) || date.isAfter(release.coveredTo())) {
                missingDates.add(date);
            } else {
                byDay.put(date, zeroes(definitions));
            }
        }

        Map<String, Object> totals = zeroes(definitions);
        if (!byDay.isEmpty()) {
            Map<String, Definition> byMetric = definitions.stream()
                    .collect(Collectors.toMap(Definition::metricId, Function.identity()));
            List<Aggregate> aggregates = warehouse.sql("""
                    SELECT biz_date, metric_key, SUM(amount_minor) AS amount_minor,
                           COUNT(DISTINCT entity_key) AS entity_count,
                           COUNT(amount_minor) AS value_count
                    FROM metrics_pub.metric_event
                    WHERE release_id = :release AND scope_key IN (:scopes) AND metric_key IN (:metrics)
                      AND biz_date BETWEEN :dateFrom AND :dateTo
                    GROUP BY GROUPING SETS ((biz_date, metric_key), (metric_key))
                    """)
                    .param("release", release.id())
                    .param("scopes", scopes)
                    .param("metrics", request.metrics())
                    .param("dateFrom", request.dateRange().from())
                    .param("dateTo", request.dateRange().to())
                    .query(Aggregate.class).list();
            for (Aggregate aggregate : aggregates) {
                Map<String, Object> target = aggregate.bizDate() == null ? totals : byDay.get(aggregate.bizDate());
                target.put(aggregate.metricKey(), valueFor(byMetric.get(aggregate.metricKey()), aggregate));
            }
        }

        String staleReason = missingDates.isEmpty() ? release.staleReason() : null;
        String availability = !missingDates.isEmpty() ? "NOT_READY" : staleReason == null ? "READY" : "STALE";
        Coverage coverage = new Coverage(availability, missingDates, staleReason);
        List<DailyRow> rows = byDay.entrySet().stream()
                .map(day -> new DailyRow(day.getKey(), day.getValue())).toList();
        return new QueryResult(
                release == null ? null : release.id(),
                request.metrics(),
                release == null ? null : release.dataAsOf(),
                coverage,
                missingDates.isEmpty() ? totals : null,
                rows);
    }

    private List<Dataset> datasets(Jwt identity, String workspaceId) {
        return platform.sql(ACCESSIBLE_DATASETS)
                .param("workspace", workspaceId)
                .param("issuer", identity.getIssuer().toString())
                .param("subject", identity.getSubject())
                .query((row, index) -> new Dataset(row.getLong("id"), row.getString("slug"),
                        row.getString("name"), row.getString("scope_dimension"), row.getString("scope_label"),
                        List.of((String[]) row.getArray("scopes").getArray())))
                .list();
    }

    private List<Definition> definitions(long datasetId) {
        return platform.sql("""
                SELECT metric_id, name, unit, aggregation
                FROM metric_definition WHERE dataset_id = :datasetId ORDER BY position, metric_id
                """)
                .param("datasetId", datasetId)
                .query(Definition.class)
                .list();
    }

    private Release activeRelease(String workspaceId, String datasetId) {
        return warehouse.sql("""
                SELECT release_id AS id, covered_from, covered_to, data_as_of, stale_reason
                FROM metrics_pub.release_health
                WHERE workspace_slug = :workspace AND dataset_slug = :dataset
                """)
                .param("workspace", workspaceId)
                .param("dataset", datasetId)
                .query(Release.class).optional().orElse(null);
    }

    private static long validate(QueryRequest request) {
        if (request.workspaceId() == null || request.datasetId() == null
                || request.metrics() == null || request.metrics().isEmpty() || request.metrics().size() > 20
                || request.metrics().stream().anyMatch(Objects::isNull)
                || !List.of("biz_date").equals(request.groupBy())
                || request.dateRange() == null || request.dateRange().from() == null || request.dateRange().to() == null) {
            throw badRequest("Workspace, dataset, metrics, date range and biz_date grouping are required");
        }
        long days = ChronoUnit.DAYS.between(request.dateRange().from(), request.dateRange().to()) + 1;
        if (days < 1 || days > 90 || request.dateRange().from().getYear() < 1
                || request.dateRange().to().getYear() > 9999) {
            throw badRequest("Date range must cover 1 to 90 days");
        }
        return days;
    }

    private static List<String> selectScopes(Dataset dataset, Map<String, List<String>> filters) {
        if (filters == null || filters.isEmpty()) {
            return dataset.scopes();
        }
        List<String> selected = filters.get(dataset.scopeDimension());
        if (filters.size() != 1 || selected == null || selected.isEmpty()
                || selected.stream().anyMatch(Objects::isNull)) {
            throw badRequest("Filters must select values for the dataset authorization dimension");
        }
        if (!dataset.scopes().containsAll(selected)) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Requested scope is not granted");
        }
        return selected.stream().distinct().toList();
    }

    private static Map<String, Object> zeroes(List<Definition> definitions) {
        Map<String, Object> result = new LinkedHashMap<>();
        for (Definition definition : definitions) {
            result.put(definition.metricId(), switch (definition.aggregation()) {
                case "MONEY" -> "0.00";
                case "DISTINCT" -> 0L;
                case "AVG_MINUTES" -> null;
                default -> throw new IllegalStateException("Unsupported aggregation");
            });
        }
        return result;
    }

    private static Object valueFor(Definition definition, Aggregate aggregate) {
        return switch (definition.aggregation()) {
            case "MONEY" -> amount(aggregate.amountMinor());
            case "DISTINCT" -> aggregate.entityCount();
            case "AVG_MINUTES" -> aggregate.amountMinor().divide(
                    BigDecimal.valueOf(aggregate.valueCount()).multiply(BigDecimal.valueOf(60_000)),
                    2, RoundingMode.HALF_UP).toPlainString();
            default -> throw new IllegalStateException("Unsupported aggregation");
        };
    }

    private static String amount(BigDecimal minor) {
        return minor.movePointLeft(2).setScale(2).toPlainString();
    }

    private static ResponseStatusException badRequest(String message) {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, message);
    }

    record DateRange(LocalDate from, LocalDate to) {}
    record MetricInfo(String id, String name, String unit) {}
    record CatalogEntry(String id, String name, String scopeDimension, String scopeLabel,
                        List<String> scopes, List<MetricInfo> metrics, DateRange defaultRange) {}
    record QueryRequest(String workspaceId, String datasetId, List<String> metrics, DateRange dateRange,
                        List<String> groupBy, Map<String, List<String>> filters) {}
    record Coverage(String status, List<LocalDate> missingDates, String staleReason) {}
    record DailyRow(LocalDate bizDate, Map<String, Object> values) {}
    record QueryResult(Long releaseId, List<String> metricVersions, OffsetDateTime dataAsOf,
                       Coverage coverage, Map<String, Object> totals, List<DailyRow> rows) {}

    private record Dataset(long id, String slug, String name, String scopeDimension,
                           String scopeLabel, List<String> scopes) {}
    private record Definition(String metricId, String name, String unit, String aggregation) {}
    private record Release(long id, LocalDate coveredFrom, LocalDate coveredTo, OffsetDateTime dataAsOf,
                           String staleReason) {}
    private record Aggregate(LocalDate bizDate, String metricKey, BigDecimal amountMinor, long entityCount,
                             long valueCount) {}
}

package dev.dataplatform.reports;

import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.Semaphore;
import java.util.function.Supplier;
import java.util.stream.Collectors;
import javax.sql.DataSource;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.dao.DataAccessException;
import org.springframework.dao.QueryTimeoutException;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.jdbc.support.JdbcTransactionManager;
import org.springframework.stereotype.Component;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.TransactionTimedOutException;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

@Component
class ReportEngine {
    private static final Set<String> NUMERIC = Set.of("numeric", "int4", "int8");
    private static final Set<String> SUPPORTED = Set.of("numeric", "int4", "int8", "text", "bool", "date", "timestamptz");
    private static final int GROUP_LIMIT = 200;
    private static final int LABEL_LIMIT = 256;
    private final JdbcClient warehouse;
    private final TransactionTemplate reads;
    private final Semaphore slots = new Semaphore(2);

    ReportEngine(@Qualifier("warehouseDataSource") DataSource source) {
        warehouse = JdbcClient.create(source);
        reads = new TransactionTemplate(new JdbcTransactionManager(source));
        reads.setReadOnly(true);
        reads.setIsolationLevel(TransactionDefinition.ISOLATION_REPEATABLE_READ);
        reads.setTimeout(5);
    }

    enum Chart { BAR, LINE, TABLE }
    enum Operation { COUNT, DISTINCT, SUM, AVG, MIN, MAX }
    record Metric(String name, Operation op, String field) {}
    record Join(long jobId, String key, String foreignKey) {}
    record Definition(long jobId, boolean followLatest, String dimension, List<Metric> metrics, Chart chart, Join join) {}
    record Source(long jobId, Long planId, String connectionName, String sourceTable,
                  long rowCount, OffsetDateTime finishedAt) {}
    record Snapshot(Source source, UUID requestKey, Map<String, String> mapping) {
        String relation() { return "snapshot_" + requestKey.toString().replace("-", ""); }
    }
    record Column(String field, String label, String type) {}
    record Table(Source source, List<Column> columns) {}
    record Row(String dimension, List<String> values) {}
    record Result(Source source, Source lookup, List<Row> rows, boolean truncated, OffsetDateTime queriedAt) {}

    private static ResponseStatusException invalid() {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST);
    }

    private static ResponseStatusException unavailable() {
        return new ResponseStatusException(HttpStatus.CONFLICT);
    }

    private <T> T query(Supplier<T> work) {
        if (!slots.tryAcquire()) throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS);
        try {
            return reads.execute(tx -> {
                warehouse.sql("SET LOCAL statement_timeout = '5s'").update();
                warehouse.sql("SET LOCAL TIME ZONE 'Asia/Shanghai'").update();
                return work.get();
            });
        } catch (TransactionTimedOutException | QueryTimeoutException timeout) {
            throw new ResponseStatusException(HttpStatus.GATEWAY_TIMEOUT);
        } catch (DataAccessException failure) {
            throw unavailable();
        } finally {
            slots.release();
        }
    }

    Table describe(Snapshot snapshot) {
        return query(() -> new Table(snapshot.source(), columns(snapshot)));
    }

    private List<Column> columns(Snapshot snapshot) {
        var available = warehouse.sql("""
                SELECT column_name, udt_name FROM information_schema.columns
                WHERE table_schema='intake_stage' AND table_name=:table AND udt_schema='pg_catalog'
                ORDER BY ordinal_position
                """).param("table", snapshot.relation())
                .query((rs,i) -> new String[]{rs.getString(1), rs.getString(2)}).list();
        var mapped = snapshot.mapping();
        if (mapped.isEmpty() || available.size() != mapped.size() || new HashSet<>(mapped.values()).size() != mapped.size())
            throw unavailable();
        var labels = mapped.entrySet().stream().collect(Collectors.toMap(Map.Entry::getValue, Map.Entry::getKey));
        return available.stream().map(column -> {
            String field = column[0], type = column[1];
            if (!labels.containsKey(field) || !field.matches("[a-z][a-z0-9_]{0,47}") || !SUPPORTED.contains(type))
                throw unavailable();
            return new Column(field, labels.get(field), type);
        }).toList();
    }

    // SQL identifiers come exclusively from verified staging metadata, never from the request.
    private record Field(String expression, String type) {}
    private static Map<String, Field> fields(List<Column> columns, String alias, String prefix) {
        return columns.stream().collect(Collectors.toMap(c -> prefix + c.field(),
                c -> new Field(alias + ".\"" + c.field() + "\"", c.type())));
    }

    private static Field require(Map<String, Field> fields, String name) {
        Field column = fields.get(name);
        if (column == null) throw invalid();
        return column;
    }

    private static String aggregate(Metric metric, Map<String, Field> fields) {
        if (metric.op() == null) throw invalid();
        if (metric.op() == Operation.COUNT) {
            if (metric.field() != null) throw invalid();
            return "count(*)";
        }
        Field field = require(fields, metric.field());
        if (metric.op() == Operation.DISTINCT) return "count(DISTINCT " + field.expression() + ")";
        if (!NUMERIC.contains(field.type())) throw invalid();
        return metric.op().name() + "(" + field.expression() + ")";
    }

    private String join(Join spec, Snapshot lookup, Map<String, Field> fields) {
        var right = fields(columns(lookup), "b", "lookup.");
        Field key = require(fields, spec.key());
        Field foreign = require(right, "lookup." + spec.foreignKey());
        if (spec.foreignKey() == null || !key.type().equals(foreign.type())) throw invalid();
        String relation = "intake_stage." + lookup.relation() + " b";
        String column = foreign.expression();
        // A duplicate lookup key would multiply rows and inflate the aggregate.
        boolean duplicates = warehouse.sql("SELECT EXISTS (SELECT 1 FROM " + relation + " WHERE "
                + column + " IS NOT NULL GROUP BY " + column + " HAVING count(*) > 1)")
                .query(Boolean.class).single();
        if (duplicates) throw new ResponseStatusException(HttpStatus.UNPROCESSABLE_ENTITY);
        fields.putAll(right);
        return " LEFT JOIN " + relation + " ON " + key.expression() + "=" + column;
    }

    Result calculate(Definition definition, Snapshot main, Snapshot lookup) {
        var metrics = definition.metrics();
        if (definition.chart() == null || metrics == null || metrics.isEmpty() || metrics.size() > 4)
            throw invalid();
        var labels = new HashSet<String>();
        for (var metric : metrics) {
            if (metric == null || metric.name() == null || metric.name().isBlank() || metric.name().length() > 40
                    || metric.name().chars().anyMatch(Character::isISOControl) || !labels.add(metric.name().strip()))
                throw invalid();
        }
        return query(() -> {
            var fields = fields(columns(main), "a", "");
            String from = " FROM intake_stage." + main.relation() + " a";
            if (lookup != null) from += join(definition.join(), lookup, fields);
            String grouping = "";
            String label = "NULL::text";
            if (definition.dimension() != null) {
                Field dimension = require(fields, definition.dimension());
                String key = dimension.expression();
                if (dimension.type().equals("timestamptz")) key += "::date";
                label = "left((" + key + ")::text," + (LABEL_LIMIT + 1) + ")";
                grouping = " GROUP BY " + key + " ORDER BY " + key + " ASC NULLS LAST";
            }
            String measures = metrics.stream().map(metric -> aggregate(metric, fields))
                    .collect(Collectors.joining(", "));
            String sql = "SELECT " + label + ", " + measures + from + grouping + " LIMIT " + (GROUP_LIMIT + 1);
            var rows = warehouse.sql(sql).query((rs,i) -> {
                String bucket = rs.getString(1);
                if (bucket != null && bucket.codePointCount(0, bucket.length()) > LABEL_LIMIT)
                    throw new ResponseStatusException(HttpStatus.PAYLOAD_TOO_LARGE);
                var values = new java.util.ArrayList<String>();
                for (int m = 0; m < metrics.size(); m++) {
                    String value = rs.getString(m + 2);
                    if (value != null && value.length() > LABEL_LIMIT)
                        throw new ResponseStatusException(HttpStatus.PAYLOAD_TOO_LARGE);
                    values.add(value);
                }
                return new Row(bucket, values);
            }).list();
            return new Result(main.source(), lookup == null ? null : lookup.source(),
                    rows.subList(0, Math.min(rows.size(), GROUP_LIMIT)), rows.size() > GROUP_LIMIT,
                    OffsetDateTime.now(ZoneOffset.UTC));
        });
    }
}

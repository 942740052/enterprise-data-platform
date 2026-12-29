package dev.dataplatform.metrics;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.util.*;
import java.util.regex.Pattern;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

import static dev.dataplatform.metrics.MetricService.*;

// This grammar produces a metric request. No user text is executed by JDBC.
final class DailySql {
    private static final Pattern TOKEN = Pattern.compile(
            "\\s+|[a-zA-Z_][a-zA-Z_0-9]*|\"[a-zA-Z_][a-zA-Z_0-9]*@[0-9]+\"|'(?:[^']|'')*+'|[0-9]+|[,;*=()]");
    private final List<String> tokens = new ArrayList<>();
    private int index;
    private final List<Column> columns = new ArrayList<>();
    private String order = "biz_date";
    private boolean descending;
    private int limit = 90;

    record Column(String field, String function) {
        String label() { return function == null ? field : function + "(" + field + ")"; }
    }

    DailySql(String sql) {
        if (sql == null || sql.isBlank() || sql.length() > 4000 || sql.indexOf(0) >= 0) throw invalid();
        var matcher = TOKEN.matcher(sql);
        int pos = 0;
        while (matcher.find()) {
            if (matcher.start() != pos) throw invalid();
            pos = matcher.end();
            if (!matcher.group().isBlank()) tokens.add(matcher.group());
        }
        if (pos != sql.length()) throw invalid();
    }

    private static ResponseStatusException invalid() {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid daily SELECT");
    }

    private String take() {
        if (index >= tokens.size()) throw invalid();
        return tokens.get(index++);
    }

    private boolean accept(String token) {
        if (index >= tokens.size() || !tokens.get(index).equalsIgnoreCase(token)) return false;
        index++;
        return true;
    }

    private void require(String token) {
        if (!accept(token)) throw invalid();
    }

    private String literal() {
        String value = take();
        if (!value.startsWith("'")) throw invalid();
        return value.substring(1, value.length() - 1).replace("''", "'");
    }

    private String field() {
        String name = take();
        if (name.startsWith("\"")) return name.substring(1, name.length() - 1);
        if (!name.equalsIgnoreCase("biz_date")) throw invalid();
        return "biz_date";
    }

    QueryRequest parse(String workspace, List<CatalogEntry> tables) {
        require("SELECT");
        boolean all = accept("*");
        if (!all) {
            do {
                if (columns.size() >= 21) throw invalid();
                String fn = tokens.get(Math.min(index, tokens.size() - 1)).toUpperCase(Locale.ROOT);
                if (Set.of("SUM", "AVG", "MIN", "MAX", "COUNT").contains(fn)) {
                    take();
                    require("(");
                    String metric = fn.equals("COUNT") && accept("*") ? "*" : field();
                    if (metric.equals("biz_date")) throw invalid();
                    columns.add(new Column(metric, fn));
                    require(")");
                } else columns.add(new Column(field(), null));
            } while (accept(","));
        }
        require("FROM");
        String slug = take().toLowerCase(Locale.ROOT);
        CatalogEntry table = tables.stream().filter(t -> t.id().equals(slug)).findFirst()
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.FORBIDDEN));
        List<String> available = table.metrics().stream().map(MetricInfo::id).toList();
        if (all) {
            columns.add(new Column("biz_date", null));
            available.forEach(id -> columns.add(new Column(id, null)));
        }
        if (columns.stream().distinct().count() != columns.size()
                || columns.stream().anyMatch(c -> (c.function() != null) != aggregate())) throw invalid();
        var metrics = columns.stream().map(Column::field)
                .filter(f -> !f.equals("biz_date") && !f.equals("*")).distinct().toList();
        if (!available.containsAll(metrics) || available.isEmpty()) throw invalid();
        DateRange dates = table.defaultRange();
        if (dates == null) throw new ResponseStatusException(HttpStatus.CONFLICT);
        Map<String, List<String>> filters = new HashMap<>();
        boolean ranged = false;
        if (accept("WHERE")) {
            do {
                if (!ranged && accept("biz_date")) {
                    require("BETWEEN");
                    try {
                        LocalDate from = LocalDate.parse(literal());
                        require("AND");
                        dates = new DateRange(from, LocalDate.parse(literal()));
                    } catch (DateTimeParseException error) { throw invalid(); }
                    ranged = true;
                } else if (filters.isEmpty() && accept(table.scopeDimension())) {
                    require("=");
                    filters.put(table.scopeDimension(), List.of(literal()));
                } else throw invalid();
            } while (accept("AND"));
        }
        if (!aggregate() && accept("ORDER")) {
            require("BY");
            order = field();
            if (!order.equals("biz_date") && !metrics.contains(order)) throw invalid();
            descending = accept("DESC");
            if (!descending) accept("ASC");
        }
        if (accept("LIMIT")) {
            try { limit = Integer.parseInt(take()); }
            catch (NumberFormatException error) { throw invalid(); }
            if (limit < 1 || limit > 90) throw invalid();
        }
        accept(";");
        if (index != tokens.size()) throw invalid();
        return new QueryRequest(workspace, slug, metrics.isEmpty() ? available.subList(0, 1) : metrics,
                dates, List.of("biz_date"), filters);
    }

    boolean aggregate() { return columns.getFirst().function() != null; }
    List<String> labels() { return columns.stream().map(Column::label).toList(); }

    private static BigDecimal number(DailyRow row, String key) {
        Object value = row.values().get(key);
        return value == null ? null : new BigDecimal(value.toString());
    }

    private static Object reduce(Column column, List<DailyRow> rows) {
        if (column.field().equals("*")) return rows.size();
        var values = rows.stream().map(r -> number(r, column.field())).filter(Objects::nonNull).toList();
        if (column.function().equals("COUNT")) return values.size();
        if (values.isEmpty()) return null;
        return switch (column.function()) {
            case "MIN" -> Collections.min(values);
            case "MAX" -> Collections.max(values);
            case "SUM" -> values.stream().reduce(BigDecimal.ZERO, BigDecimal::add);
            case "AVG" -> values.stream().reduce(BigDecimal.ZERO, BigDecimal::add)
                    .divide(BigDecimal.valueOf(values.size()), 2, RoundingMode.HALF_UP);
            default -> throw invalid();
        };
    }

    List<List<Object>> rows(QueryResult result) {
        if (aggregate()) return List.of(columns.stream().map(c -> reduce(c, result.rows())).toList());
        Comparator<DailyRow> sort = order.equals("biz_date") ? Comparator.comparing(DailyRow::bizDate)
                : Comparator.comparing(r -> number(r, order), Comparator.nullsLast(Comparator.naturalOrder()));
        return result.rows().stream().sorted(descending ? sort.reversed() : sort).limit(limit)
                .map(r -> columns.stream().map(c -> c.field().equals("biz_date")
                        ? r.bizDate() : r.values().get(c.field())).toList()).toList();
    }
}

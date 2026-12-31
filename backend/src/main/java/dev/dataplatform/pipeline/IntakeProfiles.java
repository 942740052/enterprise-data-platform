package dev.dataplatform.pipeline;

import com.fasterxml.jackson.core.JsonParser;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

/** Server-owned PostgreSQL connection configuration, shared with the snapshot worker. */
@Component
class IntakeProfiles {
    private static final String IDENTIFIER = "[a-z][a-z0-9_]{0,62}";
    private static final Set<String> TYPES = Set.of("text", "int8", "int4", "timestamptz", "date", "bool", "numeric");
    private static final Set<String> RESERVED = Set.of("oid", "ctid", "xmin", "xmax", "cmin", "cmax", "tableoid");
    private final Map<String, Profile> profiles = new LinkedHashMap<>();

    record Table(String name, Map<String, String> columns) {}
    record Label(String id, String name, String schema, Map<String, String> tables) {}
    record Column(String name, String type) {}

    record Profile(String id, String name, String host, int port, String database, String schema,
                   String user, String passwordEnv, Map<String, Table> tables) {
        void validate() {
            if (id.equals("csv-upload") || !id.matches("[a-z][a-z0-9_-]{0,62}") || name.isBlank() || !host.matches("[A-Za-z0-9.-]+")
                    || port < 1 || port > 65535 || !database.matches("[A-Za-z0-9_-]+") || !schema.matches(IDENTIFIER)
                    || user.isBlank() || user.chars().anyMatch(Character::isISOControl)
                    || !passwordEnv.matches("[A-Z][A-Z0-9_]*") || tables.isEmpty()) {
                throw new IllegalArgumentException("Invalid intake profile");
            }
            tables.forEach((key, table) -> {
                if (!key.matches(IDENTIFIER) || table.name().isBlank() || table.columns().isEmpty()
                        || !TYPES.containsAll(table.columns().values())
                        || table.columns().keySet().stream().anyMatch(k -> !k.matches(IDENTIFIER) || RESERVED.contains(k))) {
                    throw new IllegalArgumentException("Invalid intake table contract");
                }
            });
        }

        // Display labels and the credential value may change without retargeting an existing job.
        String hash() {
            var lines = new ArrayList<>(List.of(id, host, String.valueOf(port), database, schema, user, passwordEnv));
            tables.keySet().stream().sorted().forEach(table -> {
                Map<String, String> columns = tables.get(table).columns();
                columns.keySet().stream().sorted().forEach(field ->
                        lines.add(table + "." + field + ":" + columns.get(field)));
            });
            try {
                byte[] body = String.join("\n", lines).getBytes(StandardCharsets.UTF_8);
                return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(body));
            } catch (NoSuchAlgorithmException impossible) {
                throw new IllegalStateException(impossible);
            }
        }

        Label label() {
            Map<String, String> labels = new LinkedHashMap<>();
            tables.forEach((key, value) -> labels.put(key, value.name()));
            return new Label(id, name, schema, labels);
        }

        void validateMapping(String table, Map<String, String> mapping) {
            Table spec = tables.get(table);
            if (spec == null || mapping == null || mapping.isEmpty() || !spec.columns().keySet().containsAll(mapping.keySet())
                    || mapping.values().stream().distinct().count() != mapping.size()
                    || mapping.values().stream().anyMatch(v -> v == null || !v.matches("[a-z][a-z0-9_]{0,47}") || RESERVED.contains(v))) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
            }
        }

        Map<String, List<Column>> catalog() {
            String password = System.getenv(passwordEnv);
            if (password == null || password.isBlank()) throw new ResponseStatusException(HttpStatus.BAD_GATEWAY);
            String url = "jdbc:postgresql://" + host + ":" + port + "/" + database + "?connectTimeout=4&socketTimeout=6";
            if ("1".equals(System.getenv("PLATFORM_LIVE"))) {
                url += "&sslmode=verify-full&sslrootcert=/etc/platform/source-ca.crt";
            }
            var result = new LinkedHashMap<String, List<Column>>();
            try (var source = DriverManager.getConnection(url, user, password)) {
                source.setReadOnly(true);
                source.setAutoCommit(false);
                for (var entry : tables.entrySet()) {
                    var columns = entry.getValue().columns();
                    String fields = columns.keySet().stream().map(IntakeProfiles::quoted).collect(Collectors.joining(","));
                    String query = "SELECT " + fields + " FROM " + quoted(schema) + "." + quoted(entry.getKey()) + " LIMIT 0";
                    try (var statement = source.createStatement(); var rows = statement.executeQuery(query)) {
                        var meta = rows.getMetaData();
                        var checked = new ArrayList<Column>();
                        for (int i = 1; i <= meta.getColumnCount(); i++) {
                            String key = meta.getColumnName(i);
                            String type = meta.getColumnTypeName(i);
                            if (!type.equals(columns.get(key))) throw new SQLException("Column type changed");
                            checked.add(new Column(key, type));
                        }
                        result.put(entry.getKey(), checked);
                    }
                }
                return result;
            } catch (SQLException failure) {
                throw new ResponseStatusException(HttpStatus.BAD_GATEWAY);
            }
        }
    }

    private static String quoted(String identifier) {
        return "\"" + identifier + "\"";
    }

    IntakeProfiles(ObjectMapper json, @Value("${platform.intake.profiles:/etc/platform/intake.json}") Path file)
            throws IOException {
        Profile[] configured = json.copy().enable(JsonParser.Feature.STRICT_DUPLICATE_DETECTION)
                .enable(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES).readValue(file.toFile(), Profile[].class);
        for (Profile profile : configured) {
            profile.validate();
            if (profiles.putIfAbsent(profile.id(), profile) != null) throw new IllegalArgumentException("Duplicate profile");
        }
    }

    List<Label> labels() {
        return profiles.values().stream().map(Profile::label).toList();
    }

    Profile select(String id) {
        Profile result = profiles.get(id);
        if (result == null) throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        return result;
    }

    Profile bound(String id, String hash) {
        Profile result = profiles.get(id);
        if (result == null || !result.hash().equals(hash)) throw new ResponseStatusException(HttpStatus.CONFLICT);
        return result;
    }
}

package dev.dataplatform.pipeline;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.time.OffsetDateTime;
import java.util.*;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

@RestController
@RequestMapping("/api/v1/intake")
class IntakeController {
    private final JdbcClient db;
    private final ObjectMapper json;
    private final String password;
    private static final String PROFILE = "retail-trade";
    private static final String URL = "jdbc:postgresql://retail-source:5432/retail_source?connectTimeout=4&socketTimeout=6";
    private static final Map<String,List<String>> FIELDS = Map.of(
        "payments", List.of("payment_id","order_id","store_id","currency","status","event_at","amount_minor"),
        "refunds", List.of("refund_id","payment_id","currency","status","succeeded_at","delivered_at","amount_minor"));
    private static final Set<String> RESERVED = Set.of("oid","ctid","xmin","xmax","cmin","cmax","tableoid");

    IntakeController(JdbcClient db, ObjectMapper json, @Value("${RETAIL_SOURCE_PASSWORD:}") String password) {
        this.db=db;
        this.json=json;
        this.password=password;
    }

    record Source(long id, String name, String profile, boolean enabled) {}
    record Column(String name,String type) {}
    record Registration(String profile,String name) {}
    record Switch(long connectionId,Boolean enabled) {}
    record Task(long connectionId,String sourceTable,Map<String,String> mapping,UUID requestKey) {}
    record Job(long id, long connectionId, String sourceTable, String target, String status, Long rowCount,
               String errorCode, OffsetDateTime createdAt, OffsetDateTime finishedAt, Map<?,?> mapping) {}
    record Directory(List<Source> connections,List<Job> jobs) {}

    private long operator(Jwt jwt) {
        return db.sql("SELECT actor FROM intake_operators WHERE issuer=:issuer AND subject=:subject")
                .param("issuer",jwt.getIssuer().toString()).param("subject",jwt.getSubject()).query(Long.class)
                .optional().orElseThrow(()->new ResponseStatusException(HttpStatus.FORBIDDEN));
    }

    private Map<String,List<Column>> catalog(String profile) {
        if (!PROFILE.equals(profile)) throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        Map<String,List<Column>> tables=new TreeMap<>();
        try (var source=DriverManager.getConnection(URL,"retail_reader",password)) {
            source.setReadOnly(true);
            source.setAutoCommit(false);
            for (var table:FIELDS.entrySet()) {
                // All identifiers are server-defined. Validate access without returning business rows.
                String query="SELECT "+String.join(",",table.getValue())+" FROM trade."+table.getKey()+" LIMIT 0";
                try (var statement=source.createStatement(); var result=statement.executeQuery(query)) {
                    var meta=result.getMetaData();
                    var fields=new ArrayList<Column>();
                    for (int i=1;i<=meta.getColumnCount();i++)
                        fields.add(new Column(meta.getColumnName(i),meta.getColumnTypeName(i)));
                    tables.put(table.getKey(),fields);
                }
            }
            return tables;
        } catch (SQLException failed) {
            throw new ResponseStatusException(HttpStatus.BAD_GATEWAY);
        }
    }

    @PostMapping("/test")
    Map<String,List<Column>> test(@AuthenticationPrincipal Jwt jwt,@RequestBody Registration input) {
        operator(jwt);
        return catalog(input.profile());
    }

    @GetMapping
    Directory list(@AuthenticationPrincipal Jwt jwt) {
        operator(jwt);
        var connections=db.sql("SELECT id,name,profile,enabled FROM intake_connection ORDER BY id DESC")
                .query(Source.class).list();
        var jobs=db.sql("""
            SELECT id,connection_id,source_table,'intake_stage.snapshot_'||replace(request_key::text,'-','') AS target,
                   status,row_count,error_code,created_at,finished_at,mapping FROM intake_job ORDER BY id DESC LIMIT 30
            """).query((rs,i)->{
                try {
                    return new Job(rs.getLong("id"),rs.getLong("connection_id"),rs.getString("source_table"),
                            rs.getString("target"),rs.getString("status"),rs.getObject("row_count",Long.class),
                            rs.getString("error_code"),rs.getObject("created_at",OffsetDateTime.class),
                            rs.getObject("finished_at",OffsetDateTime.class),json.readValue(rs.getString("mapping"),Map.class));
                } catch (JsonProcessingException badData) { throw new IllegalStateException(badData); }
            }).list();
        return new Directory(connections,jobs);
    }

    @PostMapping("/connections")
    Source register(@AuthenticationPrincipal Jwt jwt,@RequestBody Registration input) {
        long actor=operator(jwt);
        if (input.name()==null || input.name().isBlank() || input.name().length()>50
                || input.name().chars().anyMatch(Character::isISOControl))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        catalog(input.profile());
        return db.sql("""
            INSERT INTO intake_connection(name,profile,actor)
            SELECT :name,:profile,actor FROM intake_operators WHERE actor=:actor
            ON CONFLICT DO NOTHING RETURNING id,name,profile,enabled
            """).param("actor",actor).param("name",input.name().strip()).param("profile",PROFILE)
                .query(Source.class).optional().orElseThrow(()->new ResponseStatusException(HttpStatus.CONFLICT));
    }

    @PostMapping("/enabled")
    Source toggle(@AuthenticationPrincipal Jwt jwt,@RequestBody Switch input) {
        long actor=operator(jwt);
        if (input.enabled()==null) throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        if (input.enabled()) catalog(PROFILE);
        return db.sql("""
            UPDATE intake_connection SET enabled=:enabled, actor=:actor, changed_at=clock_timestamp()
            WHERE id=:id AND EXISTS (SELECT 1 FROM intake_operators WHERE actor=:actor)
            RETURNING id,name,profile,enabled
            """).param("actor",actor).param("id",input.connectionId()).param("enabled",input.enabled())
                .query(Source.class).optional().orElseThrow(()->new ResponseStatusException(HttpStatus.NOT_FOUND));
    }

    @PostMapping("/jobs")
    Map<String,Long> create(@AuthenticationPrincipal Jwt jwt,@RequestBody Task task) throws JsonProcessingException {
        long actor=operator(jwt);
        var m=task.mapping();
        if (task.requestKey()==null || task.sourceTable()==null || !FIELDS.containsKey(task.sourceTable())
                || m==null || m.isEmpty() || !FIELDS.get(task.sourceTable()).containsAll(m.keySet())
                || new HashSet<>(m.values()).size()!=m.size()
                || m.values().stream().anyMatch(v->v==null || !v.matches("[a-z][a-z0-9_]{0,47}") || RESERVED.contains(v)))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        String mapping=json.writeValueAsString(m);
        var id=db.sql("""
            INSERT INTO intake_job(connection_id,actor,source_table,mapping,request_key)
            SELECT c.id,:actor,:table,CAST(:mapping AS jsonb),:key FROM intake_connection c
            WHERE c.id=:id AND enabled AND EXISTS (SELECT 1 FROM intake_operators WHERE actor=:actor)
            ON CONFLICT (request_key) DO UPDATE SET request_key=excluded.request_key
            WHERE intake_job.actor=excluded.actor AND intake_job.connection_id=excluded.connection_id
              AND intake_job.mapping=excluded.mapping AND intake_job.source_table=excluded.source_table
            RETURNING id
            """).param("actor",actor).param("id",task.connectionId()).param("table",task.sourceTable())
                .param("mapping",mapping).param("key",task.requestKey()).query(Long.class).optional()
                .orElseThrow(()->new ResponseStatusException(HttpStatus.CONFLICT));
        return Map.of("id",id);
    }
}

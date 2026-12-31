package dev.dataplatform.pipeline;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.multipart.MultipartFile;

@RestController
@RequestMapping("/api/v1/intake")
class IntakeController {
    private final JdbcClient db;
    private final ObjectMapper json;
    private final IntakeProfiles profiles;

    IntakeController(JdbcClient db, ObjectMapper json, IntakeProfiles profiles) {
        this.db = db;
        this.json = json;
        this.profiles = profiles;
    }

    record Source(long id, String name, String profile, boolean enabled) {}
    record Binding(String profile, String profileHash, boolean enabled, long revision) {}
    record Registration(String profile, String name) {}
    record Switch(long connectionId, Boolean enabled) {}
    record Task(long connectionId, String sourceTable, Map<String,String> mapping, UUID requestKey) {}
    record SavePlan(long connectionId, String sourceTable, Map<String,String> mapping, UUID requestKey,
                    String name, Integer intervalHours) {}
    record ChangePlan(long revision, Boolean enabled) {}
    record RunPlan(long revision, UUID requestKey) {}
    record Job(long id, long connectionId, String sourceTable, String target, String status, Long rowCount,
               String errorCode, OffsetDateTime createdAt, OffsetDateTime finishedAt, Map<String,String> mapping,
               Long planId, OffsetDateTime scheduledFor) {}
    record Plan(long id, String name, long connectionId, String sourceTable, Map<String,String> mapping,
                int intervalHours, boolean enabled, long revision, OffsetDateTime nextRunAt, Long lastJobId,
                String lastStatus) {}
    record Directory(List<IntakeProfiles.Label> profiles, List<Source> connections, List<Plan> plans, List<Job> jobs) {}

    private static ResponseStatusException badRequest() { return new ResponseStatusException(HttpStatus.BAD_REQUEST); }
    private static ResponseStatusException conflict() { return new ResponseStatusException(HttpStatus.CONFLICT); }
    private static ResponseStatusException missing() { return new ResponseStatusException(HttpStatus.NOT_FOUND); }

    private long operator(Jwt jwt) {
        return db.sql("SELECT actor FROM intake_operators WHERE issuer=:issuer AND subject=:subject")
                .param("issuer", jwt.getIssuer().toString()).param("subject", jwt.getSubject()).query(Long.class)
                .optional().orElseThrow(() -> new ResponseStatusException(HttpStatus.FORBIDDEN));
    }

    private long writer(Jwt jwt) {
        // AccessController serializes grant changes on this same row.
        db.sql("SELECT id FROM workspace WHERE slug='retail' FOR SHARE").query(Long.class).single();
        return operator(jwt);
    }

    private Binding lockConnection(long id) {
        return db.sql("""
                SELECT profile,profile_hash,enabled,revision FROM intake_connection WHERE id=:id FOR NO KEY UPDATE
                """).param("id", id).query(Binding.class).optional().orElseThrow(IntakeController::missing);
    }

    private IntakeProfiles.Profile active(Binding connection) {
        if (!connection.enabled()) throw conflict();
        return profiles.bound(connection.profile(), connection.profileHash());
    }

    private static String name(String value) {
        if (value == null || value.isBlank() || value.length() > 50 || value.chars().anyMatch(Character::isISOControl))
            throw badRequest();
        return value.strip();
    }

    private Map<String,String> mapping(ResultSet rs) throws SQLException {
        try {
            return json.readValue(rs.getString("mapping"), new TypeReference<>() {});
        } catch (JsonProcessingException invalid) {
            throw new IllegalStateException(invalid);
        }
    }

    @PostMapping("/test")
    Map<String,List<IntakeProfiles.Column>> test(@AuthenticationPrincipal Jwt jwt, @RequestBody Registration input) {
        operator(jwt);
        return profiles.select(input.profile()).catalog();
    }

    @GetMapping
    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public Directory list(@AuthenticationPrincipal Jwt jwt) {
        operator(jwt);
        var connections = db.sql("SELECT id,name,profile,enabled FROM intake_connection ORDER BY id DESC")
                .query(Source.class).list();
        var plans = db.sql("""
                SELECT p.*, last_job.id AS last_job_id, last_job.status AS last_status
                FROM intake_plan p LEFT JOIN LATERAL (
                    SELECT id,status FROM intake_job WHERE plan_id=p.id ORDER BY id DESC LIMIT 1
                ) last_job ON true ORDER BY p.id DESC
                """).query((rs,i) -> new Plan(rs.getLong("id"), rs.getString("name"), rs.getLong("connection_id"),
                rs.getString("source_table"), mapping(rs), rs.getInt("interval_hours"), rs.getBoolean("enabled"),
                rs.getLong("revision"), rs.getObject("next_run_at", OffsetDateTime.class),
                rs.getObject("last_job_id", Long.class), rs.getString("last_status"))).list();
        var jobs = db.sql("""
                SELECT id,connection_id,source_table,'intake_stage.snapshot_'||replace(request_key::text,'-','') AS target,
                       status,row_count,error_code,created_at,finished_at,mapping,plan_id,scheduled_for
                FROM intake_job ORDER BY id DESC LIMIT 30
                """).query((rs,i) -> new Job(rs.getLong("id"), rs.getLong("connection_id"), rs.getString("source_table"),
                rs.getString("target"), rs.getString("status"), rs.getObject("row_count", Long.class),
                rs.getString("error_code"), rs.getObject("created_at", OffsetDateTime.class),
                rs.getObject("finished_at", OffsetDateTime.class), mapping(rs), rs.getObject("plan_id", Long.class),
                rs.getObject("scheduled_for", OffsetDateTime.class))).list();
        return new Directory(profiles.labels(), connections, plans, jobs);
    }

    @PostMapping("/connections")
    Source register(@AuthenticationPrincipal Jwt jwt, @RequestBody Registration input) {
        long actor = operator(jwt);
        String name = name(input.name());
        var profile = profiles.select(input.profile());
        profile.catalog();
        return db.sql("""
                INSERT INTO intake_connection(name,profile,profile_hash,actor)
                SELECT :name,:profile,:hash,actor FROM intake_operators WHERE actor=:actor
                ON CONFLICT DO NOTHING RETURNING id,name,profile,enabled
                """).param("actor", actor).param("name", name).param("profile", profile.id()).param("hash", profile.hash())
                .query(Source.class).optional().orElseThrow(IntakeController::conflict);
    }

    @PostMapping("/enabled")
    @Transactional
    public Source toggle(@AuthenticationPrincipal Jwt jwt, @RequestBody Switch input) {
        long actor = writer(jwt);
        if (input.enabled() == null) throw badRequest();
        Binding binding = lockConnection(input.connectionId());
        if (binding.profile().equals("csv-upload")) throw conflict();
        if (input.enabled()) profiles.bound(binding.profile(), binding.profileHash()).catalog();
        if (!input.enabled()) {
            db.sql("""
                    UPDATE intake_plan SET enabled=false,next_run_at=NULL,revision=revision+1
                    WHERE connection_id=:id AND enabled
                    """).param("id", input.connectionId()).update();
        }
        return db.sql("""
                UPDATE intake_connection SET enabled=:enabled, actor=:actor, changed_at=clock_timestamp(),
                    revision=revision+(enabled<>:enabled)::int
                WHERE id=:id RETURNING id,name,profile,enabled
                """).param("actor", actor).param("id", input.connectionId()).param("enabled", input.enabled())
                .query(Source.class).single();
    }

    private static Map<String,String> header(byte[] file) {
        int end = 0;
        while (end < file.length && file[end] != 10 && end < 16384) end++;
        if (end == file.length || end == 16384) throw badRequest();
        String line;
        try {
            line = StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(file, 0, end)).toString()
                    .replaceFirst("^\\uFEFF", "").stripTrailing();
        } catch (CharacterCodingException invalid) {
            throw badRequest();
        }
        var result = new LinkedHashMap<String,String>();
        for (String raw : line.split(",", -1)) {
            String field = raw.strip();
            if (field.length() >= 2 && field.startsWith("\"") && field.endsWith("\""))
                field = field.substring(1, field.length()-1).strip();
            if (field.isBlank() || field.length() > 80 || field.contains("\"") || result.size() >= 64
                    || field.chars().anyMatch(Character::isISOControl)
                    || result.put(field, "column_" + (result.size()+1)) != null) throw badRequest();
        }
        return result;
    }

    @PostMapping(value = "/files", consumes = "multipart/form-data")
    @Transactional(rollbackFor = Exception.class)
    public Map<String,Long> upload(@AuthenticationPrincipal Jwt jwt, @RequestParam String name,
            @RequestParam UUID requestKey, @RequestParam MultipartFile file) throws IOException, NoSuchAlgorithmException {
        long actor = writer(jwt);
        String label = name(name);
        if (label.length() > 39) throw badRequest();
        if (file.isEmpty() || file.getSize() > 8388608) throw badRequest();
        byte[] body = file.getBytes();
        var columns = header(body);
        String digest = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(body));
        db.sql("SELECT id FROM principal WHERE id=:id FOR UPDATE").param("id", actor).query(Long.class).single();
        var previous = db.sql("""
                SELECT j.id FROM intake_job j JOIN intake_file f ON f.job_id=j.id
                WHERE j.request_key=:key AND j.actor=:actor AND f.sha256=:digest AND f.label=:label
                """).param("key", requestKey).param("actor", actor).param("digest", digest).param("label", label)
                .query(Long.class).optional();
        if (previous.isPresent()) return Map.of("id", previous.get());
        long connection = db.sql("""
                INSERT INTO intake_connection(name,profile,profile_hash,enabled,actor)
                VALUES (:name,'csv-upload',:hash,false,:actor) ON CONFLICT DO NOTHING RETURNING id
                """).param("name", label + " · " + requestKey.toString().substring(0,8))
                .param("hash", digest).param("actor", actor).query(Long.class).optional()
                .orElseThrow(IntakeController::conflict);
        long job = db.sql("""
                INSERT INTO intake_job(connection_id,actor,source_table,mapping,request_key)
                VALUES (:id,:actor,'upload',CAST(:mapping AS jsonb),:key)
                ON CONFLICT DO NOTHING RETURNING id
                """).param("id", connection).param("actor", actor).param("key", requestKey)
                .param("mapping", json.writeValueAsString(columns)).query(Long.class).optional()
                .orElseThrow(IntakeController::conflict);
        db.sql("INSERT INTO intake_file(job_id,label,sha256,content) VALUES (:id,:label,:hash,:body)")
                .param("id", job).param("label", label).param("hash", digest).param("body", body).update();
        return Map.of("id", job);
    }

    @PostMapping("/jobs")
    @Transactional
    public Map<String,Long> create(@AuthenticationPrincipal Jwt jwt, @RequestBody Task task) throws JsonProcessingException {
        long actor = writer(jwt);
        if (task.requestKey() == null) throw badRequest();
        var connection = lockConnection(task.connectionId());
        active(connection).validateMapping(task.sourceTable(), task.mapping());
        return queue(actor, task, connection.revision(), null, null);
    }

    private Map<String,Long> queue(long actor, Task task, long connectionRevision, Long plan, Long revision)
            throws JsonProcessingException {
        var params = new java.util.HashMap<String,Object>();
        params.put("actor", actor);
        params.put("id", task.connectionId());
        params.put("connectionRevision", connectionRevision);
        params.put("table", task.sourceTable());
        params.put("mapping", json.writeValueAsString(task.mapping()));
        params.put("key", task.requestKey());
        params.put("plan", plan);
        params.put("revision", revision);
        db.sql("""
                INSERT INTO intake_job(connection_id,connection_revision,actor,source_table,mapping,request_key,plan_id,plan_revision)
                VALUES (:id,:connectionRevision,:actor,:table,CAST(:mapping AS jsonb),:key,:plan,:revision)
                ON CONFLICT DO NOTHING
                """).params(params).update();
        // A pending job with a different key is a conflict, never an acknowledgement of this request.
        long id = db.sql("""
                SELECT id FROM intake_job
                WHERE request_key=:key AND actor=:actor AND connection_id=:id AND connection_revision=:connectionRevision
                  AND mapping=CAST(:mapping AS jsonb) AND source_table=:table AND scheduled_for IS NULL
                  AND plan_id IS NOT DISTINCT FROM CAST(:plan AS bigint)
                  AND plan_revision IS NOT DISTINCT FROM CAST(:revision AS bigint)
                """).params(params).query(Long.class).optional().orElseThrow(IntakeController::conflict);
        return Map.of("id", id);
    }

    @PostMapping("/plans")
    @Transactional
    public Map<String,Long> savePlan(@AuthenticationPrincipal Jwt jwt, @RequestBody SavePlan input)
            throws JsonProcessingException {
        long actor = writer(jwt);
        String label = name(input.name());
        if (input.requestKey() == null || input.intervalHours() == null
                || !Set.of(0, 1, 6, 24).contains(input.intervalHours())) throw badRequest();
        var profile = active(lockConnection(input.connectionId()));
        profile.validateMapping(input.sourceTable(), input.mapping());
        var params = Map.of("actor", actor, "name", label, "id", input.connectionId(), "table", input.sourceTable(),
                "mapping", json.writeValueAsString(input.mapping()), "key", input.requestKey(), "hours", input.intervalHours());
        var previous = db.sql("""
                SELECT id FROM intake_plan WHERE request_key=:key AND created_by=:actor AND connection_id=:id
                    AND name=:name AND source_table=:table AND mapping=CAST(:mapping AS jsonb) AND interval_hours=:hours
                """).params(params).query(Long.class).optional();
        if (previous.isPresent()) return Map.of("id", previous.get());
        profile.catalog();
        long id = db.sql("""
                INSERT INTO intake_plan(name,request_key,connection_id,created_by,actor,source_table,mapping,
                                        interval_hours,next_run_at)
                VALUES (:name,:key,:id,:actor,:actor,:table,CAST(:mapping AS jsonb),:hours,
                        CASE WHEN :hours>0 THEN statement_timestamp()+make_interval(hours => :hours) END)
                ON CONFLICT DO NOTHING RETURNING id
                """).params(params).query(Long.class).optional().orElseThrow(IntakeController::conflict);
        return Map.of("id", id);
    }

    private long connectionFor(long planId) {
        return db.sql("SELECT connection_id FROM intake_plan WHERE id=:id").param("id", planId)
                .query(Long.class).optional().orElseThrow(IntakeController::missing);
    }

    @PostMapping("/plans/{id}/enabled")
    @Transactional
    public Map<String,Long> changePlan(@AuthenticationPrincipal Jwt jwt, @PathVariable long id,
                                     @RequestBody ChangePlan change) {
        long actor = writer(jwt);
        if (change.revision() <= 0 || change.enabled() == null) throw badRequest();
        var connection = lockConnection(connectionFor(id));
        if (change.enabled()) active(connection).catalog();
        int updated = db.sql("""
                UPDATE intake_plan SET enabled=:enabled, revision=revision+1,
                    actor=CASE WHEN :enabled THEN :actor ELSE actor END,
                    next_run_at=CASE WHEN :enabled AND interval_hours>0
                                     THEN statement_timestamp()+make_interval(hours => interval_hours) END
                WHERE id=:id AND revision=:revision AND enabled<>:enabled
                """).param("actor", actor).param("enabled", change.enabled()).param("id", id)
                .param("revision", change.revision()).update();
        if (updated != 1) throw conflict();
        return Map.of("id", id);
    }

    @PostMapping("/plans/{id}/run")
    @Transactional
    public Map<String,Long> runPlan(@AuthenticationPrincipal Jwt jwt, @PathVariable long id,
                                   @RequestBody RunPlan run) throws JsonProcessingException {
        long actor = writer(jwt);
        if (run.requestKey() == null || run.revision() <= 0) throw badRequest();
        long connectionId = connectionFor(id);
        var connection = lockConnection(connectionId);
        var profile = active(connection);
        Task task = db.sql("""
                SELECT source_table,mapping FROM intake_plan p
                WHERE id=:id AND revision=:revision AND enabled
                  AND EXISTS (SELECT 1 FROM intake_operators u WHERE u.actor=p.actor)
                FOR NO KEY UPDATE OF p
                """).param("id", id).param("revision", run.revision())
                .query((rs,i) -> new Task(connectionId, rs.getString("source_table"), mapping(rs), run.requestKey()))
                .optional().orElseThrow(IntakeController::conflict);
        profile.validateMapping(task.sourceTable(), task.mapping());
        return queue(actor, task, connection.revision(), id, run.revision());
    }
}

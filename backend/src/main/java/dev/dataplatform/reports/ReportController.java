package dev.dataplatform.reports;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import dev.dataplatform.reports.ReportEngine.Definition;
import dev.dataplatform.reports.ReportEngine.Result;
import dev.dataplatform.reports.ReportEngine.Snapshot;
import dev.dataplatform.reports.ReportEngine.Source;
import dev.dataplatform.reports.ReportEngine.Table;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.OffsetDateTime;
import java.util.List;
import java.util.UUID;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

@RestController
@RequestMapping("/api/v1")
class ReportController {
    private final JdbcClient db;
    private final ReportEngine engine;
    private final ObjectMapper json;
    private static final int PAGE_SIZE = 50;

    ReportController(JdbcClient db, ReportEngine engine, ObjectMapper json) {
        this.db = db;
        this.engine = engine;
        this.json = json;
    }

    record Report(long id, String name, long revision, OffsetDateTime updatedAt, Definition definition) {}
    record Directory(List<Source> sources, Long nextBefore, List<Report> reports) {}
    record Save(Long id, Long revision, String name, Definition definition) {}
    record Archive(long revision) {}
    record Archived(long id) {}

    private static ResponseStatusException invalid() {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST);
    }

    private static ResponseStatusException conflict() {
        return new ResponseStatusException(HttpStatus.CONFLICT);
    }

    private long operator(Jwt identity) {
        return db.sql("SELECT actor FROM intake_operators WHERE issuer=:issuer AND subject=:subject")
                .param("issuer", identity.getIssuer().toString()).param("subject", identity.getSubject())
                .query(Long.class).optional().orElseThrow(() -> new ResponseStatusException(HttpStatus.FORBIDDEN));
    }

    private Report readReport(ResultSet rs, int index) throws SQLException {
        try {
            return new Report(rs.getLong("id"), rs.getString("name"), rs.getLong("revision"),
                    rs.getObject("updated_at", OffsetDateTime.class),
                    json.readValue(rs.getString("definition"), Definition.class));
        } catch (JsonProcessingException unreadable) {
            throw conflict();
        }
    }

    private Source readSource(ResultSet rs, int index) throws SQLException {
        return new Source(rs.getLong("id"), rs.getObject("plan_id", Long.class), rs.getString("connection_name"),
                rs.getString("source_table"), rs.getLong("row_count"), rs.getObject("finished_at", OffsetDateTime.class));
    }

    @GetMapping("/reports")
    Directory directory(@AuthenticationPrincipal Jwt jwt, @RequestParam(required = false) Long before) {
        long owner = operator(jwt);
        if (before != null && before <= 0) throw invalid();
        List<Source> sources = db.sql("""
                SELECT j.id, j.plan_id, c.name AS connection_name, j.source_table, j.row_count, j.finished_at
                FROM intake_job j JOIN intake_connection c ON c.id=j.connection_id
                WHERE j.status='SUCCEEDED' AND j.id<:before ORDER BY j.id DESC LIMIT :limit
                """).param("before", before == null ? Long.MAX_VALUE : before).param("limit", PAGE_SIZE + 1)
                .query(this::readSource).list();
        List<Report> reports = db.sql("""
                SELECT id, name, revision, updated_at, definition FROM studio_report
                WHERE owner_id=:owner AND NOT archived ORDER BY updated_at DESC, id DESC
                """).param("owner", owner).query(this::readReport).list();
        return new Directory(sources.subList(0, Math.min(PAGE_SIZE, sources.size())),
                sources.size() > PAGE_SIZE ? sources.get(PAGE_SIZE - 1).jobId() : null, reports);
    }

    private Snapshot snapshot(long job, boolean follow) {
        if (job < 1) throw invalid();
        var result = db.sql("""
                SELECT j.id,j.plan_id,c.name AS connection_name,j.source_table,j.row_count,j.finished_at,
                       j.request_key,j.mapping
                FROM intake_job anchor
                JOIN intake_job j ON j.connection_id=anchor.connection_id AND j.source_table=anchor.source_table
                    AND j.mapping=anchor.mapping AND j.status='SUCCEEDED'
                    AND (CASE WHEN :follow THEN j.plan_id=anchor.plan_id ELSE j.id=anchor.id END)
                JOIN intake_connection c ON c.id=j.connection_id
                WHERE anchor.id=:job AND anchor.status='SUCCEEDED'
                ORDER BY j.id DESC LIMIT 1
                """).param("job", job).param("follow", follow).query((rs, i) -> {
                    try {
                        return new Snapshot(readSource(rs, i), rs.getObject("request_key", UUID.class),
                                json.readValue(rs.getString("mapping"), new TypeReference<>() {}));
                    } catch (JsonProcessingException unreadable) {
                        throw conflict();
                    }
                }).optional();
        return result.orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND));
    }

    @GetMapping("/reports/sources/{jobId}")
    Table fields(@AuthenticationPrincipal Jwt jwt, @PathVariable long jobId) {
        operator(jwt);
        return engine.describe(snapshot(jobId, false));
    }

    private Result execute(Definition definition) {
        if (definition == null) throw invalid();
        Snapshot main = snapshot(definition.jobId(), definition.followLatest());
        Snapshot lookup = definition.join() == null ? null : snapshot(definition.join().jobId(), false);
        return engine.calculate(definition, main, lookup);
    }

    @PostMapping("/reports/preview")
    Result preview(@AuthenticationPrincipal Jwt jwt, @RequestBody Definition definition) {
        operator(jwt);
        Result result = execute(definition);
        operator(jwt);
        return result;
    }

    @PostMapping("/reports")
    Report save(@AuthenticationPrincipal Jwt jwt, @RequestBody Save input) throws JsonProcessingException {
        long owner = operator(jwt);
        if (input.name() == null || input.name().isBlank() || input.name().length() > 80
                || input.name().chars().anyMatch(Character::isISOControl)
                || (input.id() == null ? input.revision() != null
                    : input.id() <= 0 || input.revision() == null || input.revision() <= 0)) throw invalid();
        execute(input.definition());
        String definition = json.writeValueAsString(input.definition());
        JdbcClient.StatementSpec statement = input.id() == null
                ? db.sql("""
                    INSERT INTO studio_report(owner_id,name,definition)
                    SELECT actor,:name,CAST(:definition AS jsonb) FROM intake_operators WHERE actor=:owner
                    RETURNING id,name,revision,updated_at,definition
                    """)
                : db.sql("""
                    UPDATE studio_report SET name=:name, definition=CAST(:definition AS jsonb),
                        revision=revision+1, updated_at=clock_timestamp()
                    WHERE owner_id=:owner AND id=:id AND revision=:revision AND NOT archived
                      AND EXISTS (SELECT 1 FROM intake_operators WHERE actor=:owner)
                    RETURNING id,name,revision,updated_at,definition
                    """).param("id", input.id()).param("revision", input.revision());
        try {
            return statement.param("owner", owner).param("name", input.name().strip()).param("definition", definition)
                    .query(this::readReport).optional().orElseThrow(ReportController::conflict);
        } catch (DuplicateKeyException duplicate) {
            throw conflict();
        }
    }

    @PostMapping("/reports/{id}/archive")
    Archived archive(@AuthenticationPrincipal Jwt jwt, @PathVariable long id, @RequestBody Archive archive) {
        long owner = operator(jwt);
        if (id <= 0 || archive.revision() <= 0) throw invalid();
        int affected = db.sql("""
                UPDATE studio_report SET archived=true,revision=revision+1,updated_at=clock_timestamp()
                WHERE id=:id AND revision=:revision AND owner_id=:owner AND NOT archived
                    AND EXISTS (SELECT 1 FROM intake_operators WHERE actor=:owner)
                """).param("owner", owner).param("id", id).param("revision", archive.revision()).update();
        if (affected == 0) throw conflict();
        return new Archived(id);
    }

    record Recipient(long id, String name, boolean serviceAccount, boolean granted) {}
    record Shares(long revision, List<Recipient> people) {}
    record ShareChange(long revision, long targetId, Boolean granted, String reason) {}
    record SharedTitle(long id, String name, String owner, long revision, OffsetDateTime sharedAt) {}
    record SharedResult(long id, String name, String owner, long revision, ReportEngine.Chart chart,
                        List<String> columns, boolean grouped, List<ReportEngine.Row> rows, boolean truncated,
                        OffsetDateTime queriedAt, OffsetDateTime snapshotAt) {}
    private record Received(long grantId, String owner, Report report) {}

    private static ResponseStatusException missing() {
        return new ResponseStatusException(HttpStatus.NOT_FOUND);
    }

    private Shares recipients(Jwt jwt, long id, long owner, long revision) {
        List<Recipient> people = db.sql("""
                SELECT p.id,coalesce(p.display_name,p.subject) AS name,p.service_account,
                       s.id IS NOT NULL AS granted
                FROM workspace_member m JOIN workspace w ON w.id=m.workspace_id
                JOIN principal p ON m.principal_id=p.id
                LEFT JOIN studio_report_share s ON s.target_id=p.id AND s.report_id=:id
                     AND s.revision=:revision AND s.closed_at IS NULL
                WHERE w.slug='retail' AND p.issuer=:issuer AND p.id<>:owner
                ORDER BY p.service_account,name,p.id
                """).param("issuer", jwt.getIssuer().toString()).param("id", id)
                .param("revision", revision).param("owner", owner).query(Recipient.class).list();
        return new Shares(revision, people);
    }

    private Report lockReport(long id, long owner) {
        Report report = db.sql("""
                SELECT id,name,revision,updated_at,definition FROM studio_report
                WHERE id=:id AND owner_id=:owner AND NOT archived FOR UPDATE
                """).param("id", id).param("owner", owner)
                .query(this::readReport).optional().orElseThrow(ReportController::missing);
        if (report.definition().followLatest()) throw conflict();
        return report;
    }

    @GetMapping("/reports/{id}/shares")
    @Transactional
    public Shares shares(@AuthenticationPrincipal Jwt jwt, @PathVariable long id) {
        long owner = operator(jwt);
        long revision = lockReport(id, owner).revision();
        return recipients(jwt, id, owner, revision);
    }

    @PostMapping("/reports/{id}/shares")
    @Transactional
    public Shares change(@AuthenticationPrincipal Jwt jwt, @PathVariable long id, @RequestBody ShareChange cmd) {
        // Serialize against membership and role changes first, then against edits and other share requests.
        db.sql("SELECT id FROM workspace WHERE slug='retail' FOR SHARE").query(Long.class).single();
        long owner = operator(jwt);
        if (cmd.revision() < 1 || cmd.targetId() < 1 || cmd.granted() == null || cmd.reason() == null
                || cmd.reason().isBlank() || cmd.reason().length() > 500 || cmd.reason().indexOf(0) >= 0)
            throw invalid();
        if (lockReport(id, owner).revision() != cmd.revision()) throw conflict();
        Recipient target = recipients(jwt, id, owner, cmd.revision()).people().stream()
                .filter(p -> p.id() == cmd.targetId()).findFirst().orElseThrow(ReportController::missing);
        if (target.granted() == cmd.granted()) throw conflict();
        int changed = db.sql(cmd.granted() ? """
                INSERT INTO studio_report_share(report_id,revision,owner_id,target_id,reason)
                VALUES(:id,:revision,:owner,:target,:reason)
                ON CONFLICT DO NOTHING
                """ : """
                UPDATE studio_report_share SET closed_at=clock_timestamp(),close_reason=:reason
                WHERE report_id=:id AND revision=:revision AND owner_id=:owner AND target_id=:target
                  AND closed_at IS NULL
                """).param("id", id).param("owner", owner).param("revision", cmd.revision())
                .param("target", cmd.targetId()).param("reason", cmd.reason().strip()).update();
        if (changed != 1) throw conflict();
        return recipients(jwt, id, owner, cmd.revision());
    }

    @GetMapping("/shared-reports")
    List<SharedTitle> shared(@AuthenticationPrincipal Jwt jwt) {
        return db.sql("""
                SELECT id,name,owner,revision,shared_at FROM received_report
                WHERE issuer=:issuer AND subject=:subject ORDER BY shared_at DESC,id DESC
                """).param("issuer", jwt.getIssuer().toString()).param("subject", jwt.getSubject())
                .query(SharedTitle.class).list();
    }

    @GetMapping("/shared-reports/{id}")
    SharedResult sharedResult(@AuthenticationPrincipal Jwt jwt, @PathVariable long id) {
        Received received = db.sql("""
                SELECT * FROM received_report WHERE id=:id AND issuer=:issuer AND subject=:subject
                """).param("id", id).param("issuer", jwt.getIssuer().toString()).param("subject", jwt.getSubject())
                .query((rs, n) -> new Received(rs.getLong("grant_id"), rs.getString("owner"), readReport(rs,n)))
                .optional().orElseThrow(ReportController::missing);
        Report report = received.report();
        Definition def = report.definition();
        Result result = execute(def);
        // The query might have overlapped a revocation. A new grant must not revive the old request.
        db.sql("SELECT grant_id FROM received_report WHERE grant_id=:grant AND issuer=:issuer AND subject=:subject")
                .param("grant", received.grantId()).param("issuer", jwt.getIssuer().toString())
                .param("subject", jwt.getSubject()).query(Long.class).optional().orElseThrow(ReportController::missing);
        return new SharedResult(id, report.name(), received.owner(), report.revision(), def.chart(),
                def.metrics().stream().map(ReportEngine.Metric::name).toList(), def.dimension() != null,
                result.rows(), result.truncated(), result.queriedAt(), result.source().finishedAt());
    }
}

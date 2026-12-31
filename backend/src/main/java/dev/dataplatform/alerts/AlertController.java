package dev.dataplatform.alerts;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

@RestController
@RequestMapping("/api/v1/alerts")
class AlertController {
    private final JdbcClient db;
    private final AlertNotifier notifier;

    AlertController(JdbcClient db, AlertNotifier notifier) {
        this.db = db;
        this.notifier = notifier;
    }

    private record Access(long actor, long space, boolean intake) {}
    private record Receipt(Long acknowledgedBy, String note, OffsetDateTime resolvedAt) {}
    record Totals(long openCount, long acknowledgedCount, long resolvedCount) {}
    record Incident(long id, String kind, String label, long referenceId, String diagnosticCode,
                    OffsetDateTime dataAsOf, OffsetDateTime openedAt, OffsetDateTime acknowledgedAt,
                    String acknowledgedBy, String note, OffsetDateTime resolvedAt,
                    String openingDelivery, String recoveryDelivery) {}
    record Page(Totals totals, List<Incident> incidents, Long nextBefore, boolean webhookEnabled,
                OffsetDateTime pipelineScanAt, OffsetDateTime intakeScanAt, OffsetDateTime serverTime) {}
    record Acknowledgement(String note) {}
    enum Status { OPEN, ACKNOWLEDGED, RESOLVED, ALL }

    private Access authorize(Jwt jwt, String workspace) {
        return db.sql("""
                SELECT p.id AS actor,w.id AS space,
                       (w.slug='retail' AND EXISTS (SELECT 1 FROM intake_operators u WHERE u.actor=p.id)) AS intake
                FROM pipeline_operator o JOIN workspace w ON w.id=o.workspace_id
                JOIN principal p ON p.id=o.principal_id
                WHERE w.slug=:workspace AND p.issuer=:issuer AND p.subject=:subject AND NOT p.service_account
                """).param("workspace", workspace).param("issuer", jwt.getIssuer().toString()).param("subject", jwt.getSubject())
                .query(Access.class).optional().orElseThrow(() -> new ResponseStatusException(HttpStatus.FORBIDDEN));
    }

    private static final String VISIBLE = """
            WHERE i.workspace_id=:workspace AND (:intake OR i.kind NOT IN ('INTAKE_FAILED','INTAKE_STALLED'))
            """;
    private static final int PAGE_SIZE = 25;

    private OffsetDateTime observed(String monitor) {
        return db.sql("SELECT observed_at FROM alert_scan WHERE monitor=:monitor")
                .param("monitor", monitor).query(OffsetDateTime.class).optional().orElse(null);
    }

    @GetMapping
    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public Page list(@AuthenticationPrincipal Jwt jwt, @RequestParam String workspaceId,
                     @RequestParam(defaultValue = "ALL") Status status, @RequestParam(required = false) Long before) {
        Access access = authorize(jwt, workspaceId);
        if (before != null && before < 1) throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        var scope = Map.of("workspace", access.space(), "intake", access.intake());
        var totals = db.sql("""
                SELECT count(*) FILTER (WHERE resolved_at IS NULL AND acknowledged_at IS NULL) AS open_count,
                       count(*) FILTER (WHERE resolved_at IS NULL AND acknowledged_at IS NOT NULL) AS acknowledged_count,
                       count(*) FILTER (WHERE resolved_at IS NOT NULL) AS resolved_count
                FROM alert_incident i
                """ + VISIBLE).params(scope).query(Totals.class).single();
        String filter = switch (status) {
            case OPEN -> "AND i.resolved_at IS NULL AND i.acknowledged_at IS NULL";
            case ACKNOWLEDGED -> "AND i.resolved_at IS NULL AND i.acknowledged_at IS NOT NULL";
            case RESOLVED -> "AND i.resolved_at IS NOT NULL";
            case ALL -> "";
        };
        var incidents = db.sql("""
                SELECT i.id,i.kind,i.label,i.reference_id,i.diagnostic_code,i.data_as_of,i.opened_at,
                       i.acknowledged_at,coalesce(p.display_name,'成员 #' || p.id) AS acknowledged_by,i.note,
                       i.resolved_at,o.state AS opening_delivery,r.state AS recovery_delivery
                FROM alert_incident i LEFT JOIN principal p ON p.id=i.acknowledged_by
                JOIN alert_delivery o ON o.incident_id=i.id AND o.transition='OPENED'
                LEFT JOIN alert_delivery r ON r.incident_id=i.id AND r.transition='RESOLVED'
                """ + VISIBLE + filter + " AND i.id<:before ORDER BY i.id DESC LIMIT :size")
                .params(scope).param("before", before == null ? Long.MAX_VALUE : before).param("size", PAGE_SIZE+1)
                .query(Incident.class).list();
        boolean more = incidents.size() > PAGE_SIZE;
        return new Page(totals, more ? incidents.subList(0, PAGE_SIZE) : incidents,
                more ? incidents.get(PAGE_SIZE-1).id() : null, notifier.enabled(), observed("PIPELINE"),
                access.intake() ? observed("INTAKE") : null,
                db.sql("SELECT clock_timestamp()").query(OffsetDateTime.class).single());
    }

    @PostMapping("/{id}/acknowledge")
    @Transactional
    public Map<String,Long> acknowledge(@AuthenticationPrincipal Jwt jwt, @RequestParam String workspaceId,
                                        @PathVariable long id, @RequestBody Acknowledgement input) {
        // Coordinate grant changes with AccessController before accepting an acknowledgement.
        db.sql("SELECT id FROM workspace WHERE slug=:slug FOR SHARE").param("slug", workspaceId)
                .query(Long.class).optional();
        Access access = authorize(jwt, workspaceId);
        String note = input.note() == null ? "" : input.note().strip();
        if (id < 1 || note.isBlank() || note.length() > 280 || note.chars().anyMatch(c -> c == 0))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        var receipt = db.sql("SELECT acknowledged_by,note,resolved_at FROM alert_incident i " +
                        VISIBLE + " AND i.id=:id FOR UPDATE")
                .param("workspace", access.space()).param("intake", access.intake()).param("id", id)
                .query(Receipt.class).optional().orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND));
        if (receipt.acknowledgedBy() != null && receipt.acknowledgedBy() == access.actor() && note.equals(receipt.note()))
            return Map.of("id", id);
        if (receipt.acknowledgedBy() != null || receipt.resolvedAt() != null)
            throw new ResponseStatusException(HttpStatus.CONFLICT);
        db.sql("""
                UPDATE alert_incident SET acknowledged_by=:actor,acknowledged_at=clock_timestamp(),note=:note WHERE id=:id
                """).param("actor", access.actor()).param("note", note).param("id", id).update();
        return Map.of("id", id);
    }
}

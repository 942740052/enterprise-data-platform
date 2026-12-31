package dev.dataplatform.alerts;

import com.fasterxml.jackson.databind.ObjectMapper;
import jakarta.annotation.PreDestroy;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.Map;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
class AlertNotifier {
    private static final Logger log = LoggerFactory.getLogger(AlertNotifier.class);
    private final JdbcClient db;
    private final ObjectMapper json;
    private final URI endpoint;
    private final HttpClient client;
    private final ExecutorService sender = Executors.newSingleThreadExecutor(
            Thread.ofPlatform().name("alert-notifier").daemon(true).factory());
    private final AtomicBoolean busy = new AtomicBoolean();

    AlertNotifier(JdbcClient db, ObjectMapper json, @Value("${PLATFORM_ALERT_WEBHOOK:}") String configured) {
        this.db = db;
        this.json = json;
        this.endpoint = endpoint(configured);
        this.client = endpoint == null ? null : HttpClient.newBuilder()
                .connectTimeout(Duration.ofSeconds(3)).followRedirects(HttpClient.Redirect.NEVER).build();
    }

    private static URI endpoint(String value) {
        if (value.isBlank()) return null;
        try {
            URI uri = URI.create(value.strip());
            if ("https".equalsIgnoreCase(uri.getScheme()) && uri.getHost() != null &&
                    uri.getRawUserInfo() == null && uri.getFragment() == null &&
                    uri.getPort() != 0 && uri.getPort() <= 65535) return uri;
        } catch (IllegalArgumentException ignored) {
            // Never pass a URL containing a token to the logger or exception chain.
        }
        throw new IllegalArgumentException("PLATFORM_ALERT_WEBHOOK must be an HTTPS endpoint");
    }

    boolean enabled() {
        return endpoint != null;
    }

    void enqueue(long incident, String transition, long reference) {
        db.sql("""
                INSERT INTO alert_delivery(incident_id,transition,reference_id,state)
                VALUES (:id,:transition,:reference,:state)
                """).param("id", incident).param("transition", transition).param("reference", reference)
                .param("state", enabled() ? "PENDING" : "SKIPPED").update();
    }

    private record Event(UUID id, long incidentId, String transition, long referenceId,
                         OffsetDateTime occurredAt, int attempts, String workspaceId, String kind) {}

    // Claim one notification atomically. A crash leaves a short lease, not a held database connection.
    private Optional<Event> claim() {
        return db.sql("""
                WITH candidate AS (
                    SELECT d.id FROM alert_delivery d
                    WHERE d.state='PENDING' AND d.attempts < 3 AND d.next_attempt_at <= clock_timestamp()
                      AND (d.transition='OPENED' OR NOT EXISTS (
                          SELECT 1 FROM alert_delivery earlier WHERE earlier.incident_id=d.incident_id
                            AND earlier.transition='OPENED' AND earlier.state='PENDING'))
                    ORDER BY d.next_attempt_at,d.id LIMIT 1 FOR UPDATE OF d SKIP LOCKED
                ), leased AS (
                    UPDATE alert_delivery d SET attempts=attempts+1,next_attempt_at=clock_timestamp()+interval '30 seconds'
                    FROM candidate WHERE d.id=candidate.id RETURNING d.*
                )
                SELECT e.id,e.incident_id,e.transition,e.reference_id,e.occurred_at,e.attempts,
                       w.slug AS workspace_id,i.kind
                FROM leased e JOIN alert_incident i ON i.id=e.incident_id JOIN workspace w ON w.id=i.workspace_id
                """).query(Event.class).optional();
    }

    private boolean send(Event event) throws InterruptedException {
        try {
            String body = json.writeValueAsString(Map.of(
                    "deliveryId", event.id(), "incidentId", event.incidentId(), "workspaceId", event.workspaceId(),
                    "kind", event.kind(), "transition", event.transition(), "referenceId", event.referenceId(),
                    "occurredAt", event.occurredAt().toInstant().toString()));
            HttpRequest request = HttpRequest.newBuilder(endpoint)
                    .timeout(Duration.ofSeconds(5)).header("Content-Type", "application/json")
                    .header("Idempotency-Key", event.id().toString())
                    .POST(HttpRequest.BodyPublishers.ofString(body)).build();
            var response = client.send(request, HttpResponse.BodyHandlers.ofInputStream());
            try (var ignored = response.body()) {
                return response.statusCode() >= 200 && response.statusCode() < 300;
            }
        } catch (IOException | IllegalArgumentException failure) {
            return false;
        }
    }

    private void deliver() {
        try {
            db.sql("""
                    UPDATE alert_delivery SET state='FAILED'
                    WHERE state='PENDING' AND attempts=3 AND next_attempt_at <= clock_timestamp()
                    """).update();
            for (int i = 0; i < 10 && !Thread.currentThread().isInterrupted(); i++) {
                var next = claim();
                if (next.isEmpty()) return;
                Event event = next.get();
                boolean sent = send(event);
                String state = sent ? "SENT" : event.attempts() < 3 ? "PENDING" : "FAILED";
                db.sql("""
                        UPDATE alert_delivery SET state=:state, next_attempt_at=clock_timestamp() +
                            CASE WHEN attempts=1 THEN interval '10 seconds' ELSE interval '60 seconds' END
                        WHERE id=:id AND attempts=:attempt AND state='PENDING'
                        """).param("state", state).param("id", event.id()).param("attempt", event.attempts()).update();
                if (!sent) log.warn("Delivery {} unsuccessful on attempt {}", event.id(), event.attempts());
            }
        } catch (InterruptedException interrupted) {
            Thread.currentThread().interrupt();
        } catch (RuntimeException failure) {
            log.warn("Alert delivery interrupted ({})", failure.getClass().getSimpleName());
        } finally {
            busy.set(false);
        }
    }

    @Scheduled(fixedDelay = 2000)
    void poll() {
        if (enabled() && busy.compareAndSet(false, true)) sender.execute(this::deliver);
    }

    @PreDestroy
    void close() {
        sender.shutdownNow();
    }
}

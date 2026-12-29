package dev.dataplatform.pipeline;

import java.util.List;
import java.util.Set;
import java.util.HashSet;
import javax.sql.DataSource;
import org.springframework.beans.factory.annotation.Qualifier;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.core.JsonProcessingException;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.simple.JdbcClient;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

@RestController
@RequestMapping("/api/v1/flow")
class FlowController {
    private final JdbcClient jdbc;
    private final ObjectMapper json;
    private final JdbcClient warehouse;
    FlowController(JdbcClient jdbc, ObjectMapper json, @Qualifier("warehouseDataSource") DataSource dataSource) {
        this.jdbc = jdbc;
        this.json = json;
        this.warehouse = JdbcClient.create(dataSource);
    }

    record Gate(String name, String kind, Integer threshold, Integer x, Integer y, String sql) {
        boolean queryGate() { return "SQL_MIN".equals(kind) || "SQL_MAX".equals(kind); }
    }
    record Link(Integer source, Integer target) {}
    record Plan(List<Gate> gates, List<Link> links) {
        boolean valid(boolean applying) {
            if (gates==null || links==null || gates.size()>8 || links.size()>64) return false;
            var names = new HashSet<>(List.of("数据接入","清洗与校验","版本发布"));
            for (Gate g : gates) {
                if (g==null || g.name()==null || g.name().isBlank() || g.name().length()>24
                        || g.name().chars().anyMatch(Character::isISOControl)
                        || !names.add(g.name().strip()) || g.kind()==null
                        || !Set.of("MIN_ROWS","MAX_ROWS","MIN_DAYS","SQL_MIN","SQL_MAX").contains(g.kind())
                        || (g.queryGate() && (g.sql()==null || g.sql().isBlank()))
                        || (g.sql()!=null && (g.sql().length()>500 || g.sql().indexOf(0)>=0))
                        || g.threshold()==null || g.threshold()<0 || g.threshold()>1000000000
                        || g.x()==null || g.x()<0 || g.x()>100 || g.y()==null || g.y()<0 || g.y()>100)
                    return false;
            }
            int n = 3 + gates.size();
            boolean[][] path = new boolean[n][n];
            path[0][1] = path[1][2] = true;
            for (Link edge : links) {
                if (edge==null || edge.source()==null || edge.target()==null) return false;
                int a=edge.source(), b=edge.target();
                if (a<0 || b<0 || a>=n || b>=n || (a<3 && b<3) || a==b || path[a][b]) return false;
                path[a][b]=true;
            }
            if (!applying) return true;
            for (int k=0;k<n;k++)
                for (int i=0;i<n;i++)
                    for (int j=0;j<n;j++) path[i][j] |= path[i][k] && path[k][j];
            for (int i=0;i<n;i++)
                if (path[i][i] || (i>=3 && (!path[0][i] || !path[i][2]
                        || (gates.get(i-3).queryGate() && !path[1][i])))) return false;
            return true;
        }
    }
    record State(long revision, String draft, int hours, int activeHours, Plan plan) {}
    record Change(String workspaceId, String datasetId, Long revision, List<Integer> draft, Integer hours, Boolean apply, Plan plan) {}

    private static final String ACCESS = """
            FROM principal p JOIN release_operator o ON o.principal_id=p.id
            JOIN workspace w ON w.id=o.workspace_id
            JOIN metric_dataset d ON d.workspace_id=w.id
            LEFT JOIN LATERAL (
                SELECT revision, draft, hours, plan FROM flow_revision WHERE dataset_id=d.id
                ORDER BY revision DESC LIMIT 1
            ) last_rev ON true
            WHERE p.issuer=:issuer AND p.subject=:subject AND NOT p.service_account
              AND w.slug=:space AND d.slug=:dataset
            """;

    private JdbcClient.StatementSpec scoped(String sql, Jwt jwt, String space, String dataset) {
        return jdbc.sql(sql).param("issuer", jwt.getIssuer().toString()).param("subject", jwt.getSubject())
                .param("space", space).param("dataset", dataset);
    }

    @GetMapping
    State read(@AuthenticationPrincipal Jwt jwt, @RequestParam String workspaceId, @RequestParam String datasetId) {
        return scoped("""
                SELECT coalesce(last_rev.revision,0) AS revision, last_rev.draft, last_rev.plan,
                       coalesce(last_rev.hours,1) AS hours,
                       coalesce((SELECT hours FROM flow_schedule WHERE workspace=w.slug AND dataset=d.slug),1) AS active_hours
                """ + ACCESS, jwt, workspaceId, datasetId).query((rs,i) -> {
                    String plan = rs.getString("plan");
                    try {
                        return new State(rs.getLong("revision"),rs.getString("draft"),rs.getInt("hours"),
                                rs.getInt("active_hours"),plan==null ? null : json.readValue(plan, Plan.class));
                    } catch (JsonProcessingException invalid) { throw new IllegalStateException(invalid); }
                }).optional()
                .orElseThrow(() -> new ResponseStatusException(HttpStatus.FORBIDDEN));
    }

    record Debug(String workspaceId, String datasetId, long batchId, String sql) {}
    record Preview(long batchId, long actual) {}

    @PostMapping("/debug")
    Preview debug(@AuthenticationPrincipal Jwt jwt, @RequestBody Debug input) {
        read(jwt,input.workspaceId(),input.datasetId());
        if (input.batchId()<1 || input.sql()==null || input.sql().length()>500 || input.sql().indexOf(0)>=0)
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        return warehouse.sql("""
                SELECT metrics_pub.flow_scalar(id,:stmt) AS actual FROM metrics_pub.pipeline_run_summary
                WHERE workspace_slug=:space AND dataset_slug=:dataset AND id=:batch AND has_quality_results
                """).param("stmt",input.sql()).param("space",input.workspaceId())
                .param("dataset",input.datasetId()).param("batch",input.batchId())
                .query((rs,i)->{
                    long actual=rs.getLong("actual");
                    if (rs.wasNull()) throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
                    return new Preview(input.batchId(),actual);
                }).optional().orElseThrow(()->new ResponseStatusException(HttpStatus.NOT_FOUND));
    }

    @PostMapping
    State save(@AuthenticationPrincipal Jwt jwt, @RequestBody Change change) throws JsonProcessingException {
        State before = read(jwt, change.workspaceId(), change.datasetId());
        if (change.revision()!=null && before.revision()!=change.revision()) throw new ResponseStatusException(HttpStatus.CONFLICT);
        List<Integer> draft = change.draft();
        // Three upstream indices followed by three x/y coordinate pairs (percent).
        if (change.hours()==null || change.apply()==null || change.revision()==null
                || draft == null || draft.size()!=9 || draft.contains(null)
                || draft.subList(0,3).stream().anyMatch(i -> i < -1 || i > 2)
                || draft.subList(3,9).stream().anyMatch(i -> i < 0 || i > 100)
                || !Set.of(0,1,6,12,24).contains(change.hours())
                || (change.plan()==null && before.plan()!=null)
                || (change.plan()!=null && !change.plan().valid(change.apply()))
                || (change.apply() && !draft.subList(0,3).equals(List.of(-1,0,1))))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
        if (change.apply() && change.plan()!=null) {
            for (Gate gate:change.plan().gates()) {
                if (gate.queryGate() && !warehouse.sql("SELECT metrics_pub.flow_scalar(0,:stmt) IS NOT NULL")
                        .param("stmt",gate.sql()).query(Boolean.class).single())
                    throw new ResponseStatusException(HttpStatus.BAD_REQUEST);
            }
        }
        int saved = scoped("""
                INSERT INTO flow_revision(dataset_id,revision,actor_id,draft,hours,applied,plan)
                SELECT d.id,:rev+1,p.id,:draft,:hours,:apply,CAST(:plan AS jsonb)
                """ + ACCESS + " AND coalesce(last_rev.revision,0)=:rev ON CONFLICT DO NOTHING",
                jwt, change.workspaceId(), change.datasetId())
                .param("rev", change.revision()).param("draft", draft.toString())
                .param("plan",change.plan()==null ? null : json.writeValueAsString(change.plan()))
                .param("hours", change.hours()).param("apply", change.apply()).update();
        if (saved!=1) throw new ResponseStatusException(HttpStatus.CONFLICT);
        return new State(change.revision()+1, draft.toString(), change.hours(),
                change.apply() ? change.hours() : before.activeHours(),change.plan());
    }
}

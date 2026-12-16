package dev.dataplatform.metrics;

import java.util.List;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequestMapping("/api/v1")
class MetricController {
    private final MetricService service;

    MetricController(MetricService service) {
        this.service = service;
    }

    @GetMapping("/metric-datasets")
    List<MetricService.CatalogEntry> catalog(
            @AuthenticationPrincipal Jwt identity, @RequestParam String workspaceId) {
        return service.catalog(identity, workspaceId);
    }

    @PostMapping("/metrics/query")
    MetricService.QueryResult query(
            @AuthenticationPrincipal Jwt identity, @RequestBody MetricService.QueryRequest request) {
        return service.query(identity, request);
    }
}

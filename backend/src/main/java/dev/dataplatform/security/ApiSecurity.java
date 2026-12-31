package dev.dataplatform.security;

import jakarta.servlet.DispatcherType;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpMethod;
import org.springframework.security.config.Customizer;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.web.SecurityFilterChain;

@Configuration
public class ApiSecurity {
    @Bean
    SecurityFilterChain apiSecurityFilterChain(HttpSecurity http) throws Exception {
        return http
                .csrf(csrf -> csrf.disable())
                .sessionManagement(session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                .authorizeHttpRequests(auth -> auth
                        .dispatcherTypeMatchers(DispatcherType.ERROR).permitAll()
                        .requestMatchers(HttpMethod.GET, "/actuator/health").permitAll()
                        .requestMatchers(HttpMethod.GET, "/api/v1/reports", "/api/v1/reports/sources/*",
                                "/api/v1/reports/*/shares", "/api/v1/shared-reports", "/api/v1/shared-reports/*",
                                "/api/v1/alerts").authenticated()
                        .requestMatchers(HttpMethod.POST, "/api/v1/reports", "/api/v1/reports/preview",
                                "/api/v1/reports/*/shares",
                                "/api/v1/reports/*/archive", "/api/v1/alerts/*/acknowledge",
                                "/api/v1/intake/files").authenticated()
                        .requestMatchers(HttpMethod.GET, "/api/v1/intake").authenticated()
                        .requestMatchers(HttpMethod.POST, "/api/v1/intake/test", "/api/v1/intake/connections",
                                "/api/v1/intake/enabled", "/api/v1/intake/jobs", "/api/v1/intake/plans",
                                "/api/v1/intake/plans/*/enabled", "/api/v1/intake/plans/*/run").authenticated()
                        .requestMatchers(HttpMethod.GET, "/api/v1/session", "/api/v1/workspaces",
                                "/api/v1/metric-datasets", "/api/v1/pipeline-runs", "/api/v1/flow/events", "/api/v1/assets", "/api/v1/overview",
                                "/api/v1/quality/results", "/api/v1/releases", "/api/v1/operations",
                                "/api/v1/operations/*", "/api/v1/backfills", "/api/v1/access", "/api/v1/sql/history", "/api/v1/flow").authenticated()
                        .requestMatchers(HttpMethod.POST, "/api/v1/metrics/query", "/api/v1/access", "/api/v1/sql/query",
                                "/api/v1/flow", "/api/v1/flow/debug", "/api/v1/datasets/*/rollback", "/api/v1/datasets/*/resume",
                                "/api/v1/datasets/*/backfills", "/api/v1/backfills/*/approve",
                                "/api/v1/backfills/*/reject").authenticated()
                        .anyRequest().denyAll())
                .oauth2ResourceServer(oauth -> oauth.jwt(Customizer.withDefaults()))
                .build();
    }
}

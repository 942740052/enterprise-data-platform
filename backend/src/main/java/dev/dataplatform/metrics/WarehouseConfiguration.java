package dev.dataplatform.metrics;

import com.zaxxer.hikari.HikariDataSource;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration(proxyBeanMethods = false)
class WarehouseConfiguration {
    @Bean(defaultCandidate = false, destroyMethod = "close")
    HikariDataSource warehouseDataSource(
            @Value("${platform.warehouse.url}") String url,
            @Value("${platform.warehouse.username}") String username,
            @Value("${platform.warehouse.password}") String password) {
        HikariDataSource pool = new HikariDataSource();
        pool.setJdbcUrl(url);
        pool.setUsername(username);
        pool.setPassword(password);
        pool.setPoolName("warehouse-reader");
        pool.setReadOnly(true);
        pool.setMaximumPoolSize(5);
        return pool;
    }
}

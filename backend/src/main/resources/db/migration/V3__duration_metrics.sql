ALTER TABLE metric_definition DROP CONSTRAINT metric_definition_aggregation_check;
ALTER TABLE metric_definition ADD CONSTRAINT metric_definition_aggregation_check
    CHECK (aggregation IN ('MONEY', 'DISTINCT', 'AVG_MINUTES'));

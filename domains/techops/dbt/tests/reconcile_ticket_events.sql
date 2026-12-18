with source_events as (
    select team_id as scope_key, (created_at at time zone 'Asia/Shanghai')::date as biz_date,
           1 as created, 0 as resolved, 0 as duration_ms
    from {{ source('techops_ods', 'tickets') }}
    union all
    select team_id, (resolved_at at time zone 'Asia/Shanghai')::date, 0, 1,
           round(extract(epoch from (resolved_at - created_at)) * 1000)::bigint
    from {{ source('techops_ods', 'tickets') }} where status = 'resolved'
), expected as (
    select scope_key, biz_date, sum(created) as created, sum(resolved) as resolved,
           sum(duration_ms) as duration_ms
    from source_events group by scope_key, biz_date
), modeled as (
    select scope_key, biz_date,
           count(distinct entity_key) filter (where metric_key = 'tickets_created@1') as created,
           count(distinct entity_key) filter (where metric_key = 'tickets_resolved@1') as resolved,
           count(amount_minor) filter (where metric_key = 'avg_resolution_minutes@1') as durations,
           coalesce(sum(amount_minor) filter (where metric_key = 'avg_resolution_minutes@1'), 0) as duration_ms
    from {{ ref('ticket_metric_events') }} group by scope_key, biz_date
)
select scope_key, biz_date
from expected full join modeled using (scope_key, biz_date)
where (expected.created, expected.resolved, expected.resolved, expected.duration_ms)
   is distinct from (modeled.created, modeled.resolved, modeled.durations, modeled.duration_ms)

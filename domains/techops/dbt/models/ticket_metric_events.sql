with tickets as (
    select
        ticket_id, team_id,
        (created_at at time zone 'Asia/Shanghai')::date as creation_day,
        (resolved_at at time zone 'Asia/Shanghai')::date as resolution_day,
        round(extract(epoch from (resolved_at - created_at)) * 1000)::bigint as duration_ms
    from {{ source('techops_ods', 'tickets') }}
)
select 'tickets_created@1'::text as metric_key, ticket_id as event_key,
    creation_day as biz_date, team_id as scope_key, null::bigint as amount_minor, ticket_id as entity_key
from tickets
union all
select 'tickets_resolved@1', ticket_id, resolution_day, team_id, null, ticket_id
from tickets
where resolution_day is not null
union all
select 'avg_resolution_minutes@1', ticket_id, resolution_day, team_id, duration_ms, null
from tickets
where resolution_day is not null

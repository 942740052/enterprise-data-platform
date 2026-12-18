with source_events as (
    select store_id as scope_key, (event_at at time zone 'Asia/Shanghai')::date as biz_date,
           amount_minor as paid, 0 as refunded, order_id
    from {{ source('retail_ods', 'payments') }} where status = 'succeeded'
    union all
    select p.store_id, (r.succeeded_at at time zone 'Asia/Shanghai')::date, 0, r.amount_minor, null
    from {{ source('retail_ods', 'refunds') }} r
    join {{ source('retail_ods', 'payments') }} p using (payment_id)
    where r.status = 'succeeded'
), expected as (
    select scope_key, biz_date, sum(paid) as paid, sum(refunded) as refunded,
           count(distinct order_id) as orders
    from source_events group by scope_key, biz_date
), modeled as (
    select scope_key, biz_date,
           coalesce(sum(amount_minor) filter (where metric_key = 'paid_amount@1'), 0) as paid,
           coalesce(sum(amount_minor) filter (where metric_key = 'refund_amount@1'), 0) as refunded,
           sum(amount_minor) filter (where metric_key = 'net_receipts@1') as net,
           count(distinct entity_key) filter (where metric_key = 'paid_order_count@1') as orders
    from {{ ref('trade_metric_events') }} group by scope_key, biz_date
)
select scope_key, biz_date
from expected full join modeled using (scope_key, biz_date)
where (expected.paid, expected.refunded, expected.paid - expected.refunded, expected.orders)
   is distinct from (modeled.paid, modeled.refunded, modeled.net, modeled.orders)

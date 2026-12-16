with successful_payments as (
    select
        payment_id,
        order_id,
        store_id,
        (event_at at time zone 'Asia/Shanghai')::date as biz_date,
        amount_minor
    from {{ source('retail_ods', 'payments') }}
    where status = 'succeeded'
),
successful_refunds as (
    select
        refunds.refund_id,
        payments.store_id,
        (refunds.succeeded_at at time zone 'Asia/Shanghai')::date as biz_date,
        refunds.amount_minor
    from {{ source('retail_ods', 'refunds') }} as refunds
    join successful_payments as payments using (payment_id)
    where refunds.status = 'succeeded'
)
select
    'paid_amount@1'::text as metric_key,
    payment_id as event_key,
    biz_date,
    store_id as scope_key,
    amount_minor,
    null::text as entity_key
from successful_payments
union all
select 'refund_amount@1', refund_id, biz_date, store_id, amount_minor, null
from successful_refunds
union all
select 'net_receipts@1', 'payment:' || payment_id, biz_date, store_id, amount_minor, null
from successful_payments
union all
select 'net_receipts@1', 'refund:' || refund_id, biz_date, store_id, -amount_minor, null
from successful_refunds
union all
select 'paid_order_count@1', payment_id, biz_date, store_id, null, order_id
from successful_payments

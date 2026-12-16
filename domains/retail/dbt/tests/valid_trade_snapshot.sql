with payments as (
    select * from {{ source('retail_ods', 'payments') }}
),
refunds as (
    select * from {{ source('retail_ods', 'refunds') }}
)
select payment_id as record_id
from payments
where currency <> 'CNY'
   or status not in ('succeeded', 'failed', 'pending', 'cancelled')
   or amount_minor <= 0 or btrim(store_id) = '' or btrim(order_id) = ''
union all
select refunds.refund_id
from refunds
left join payments using (payment_id)
where refunds.currency <> 'CNY'
   or refunds.status not in ('succeeded', 'failed', 'pending', 'cancelled')
   or refunds.amount_minor <= 0
   or (refunds.status = 'succeeded' and payments.status is distinct from 'succeeded')
union all
select payments.payment_id
from payments
join refunds using (payment_id)
where refunds.status = 'succeeded'
group by payments.payment_id, payments.amount_minor
having sum(refunds.amount_minor) > payments.amount_minor

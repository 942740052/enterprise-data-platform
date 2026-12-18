select payment_id as record_id
from {{ source('retail_ods', 'payments') }}
where currency <> 'CNY'
   or status not in ('succeeded', 'failed', 'pending', 'cancelled')
   or amount_minor <= 0 or btrim(store_id) = '' or btrim(order_id) = '' or btrim(payment_id) = ''
union all
select refund_id
from {{ source('retail_ods', 'refunds') }}
where currency <> 'CNY'
   or status not in ('succeeded', 'failed', 'pending', 'cancelled')
   or amount_minor <= 0 or btrim(refund_id) = '' or btrim(payment_id) = ''

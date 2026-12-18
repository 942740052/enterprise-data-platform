select refunds.refund_id
from {{ source('retail_ods', 'refunds') }} refunds
left join {{ source('retail_ods', 'payments') }} payments using (payment_id)
where refunds.status = 'succeeded' and payments.status is distinct from 'succeeded'

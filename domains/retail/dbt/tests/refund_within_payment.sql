select payments.payment_id
from {{ source('retail_ods', 'payments') }} payments
join {{ source('retail_ods', 'refunds') }} refunds using (payment_id)
where refunds.status = 'succeeded'
group by payments.payment_id, payments.amount_minor
having sum(refunds.amount_minor) > payments.amount_minor

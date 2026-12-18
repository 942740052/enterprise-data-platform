select ticket_id
from {{ source('techops_ods', 'tickets') }}
where resolved_at < created_at

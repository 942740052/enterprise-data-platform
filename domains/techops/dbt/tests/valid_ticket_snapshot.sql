select ticket_id
from {{ source('techops_ods', 'tickets') }}
where btrim(ticket_id) = '' or btrim(team_id) = ''
   or status not in ('open', 'resolved')
   or (status = 'resolved') is distinct from (resolved_at is not null)
   or resolved_at < created_at

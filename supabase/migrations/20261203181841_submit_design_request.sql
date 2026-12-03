-- Turns a customer draft into an immutable submission in one transaction (PRD FR-08, AC-08):
-- design_versions revision 1, the design marked submitted, the quotation request and its first
-- status event. Called only by the backend (service_role) through the Data API's RPC endpoint.
--
-- Errors are raised with fixed messages the backend maps to HTTP statuses:
--   draft_not_found   -> 404  (unknown id, wrong session token, expired or already submitted)
--   revision_conflict -> 409  (the draft changed since the client last saw it)
--   idempotency_key_reused -> 409 (the key belongs to a different design)
create function public.submit_design_request(
  p_design_id uuid,
  p_token_hash text,
  p_revision integer,
  p_customer_name text,
  p_phone text,
  p_email text,
  p_customer_notes text,
  p_idempotency_key text
) returns table (request_id uuid, reference text)
language plpgsql security invoker set search_path = '' as $$
declare
  d public.designs;
  r public.quotation_requests;
  v_version_id uuid;
begin
  -- Lock first, so a concurrent retry with the same key waits and then sees the committed request.
  select * into d from public.designs where id = p_design_id for update;

  select * into r from public.quotation_requests where idempotency_key = p_idempotency_key;
  if found then
    if r.design_id <> p_design_id then
      raise exception 'idempotency_key_reused';
    end if;
    return query select r.id, r.reference;
    return;
  end if;

  if d.id is null or d.state <> 'draft' or d.session_token_hash is distinct from p_token_hash
     or d.expires_at < now() then
    raise exception 'draft_not_found';
  end if;
  if d.draft_revision <> p_revision then
    raise exception 'revision_conflict';
  end if;

  insert into public.design_versions (design_id, revision, design, schema_version, catalog_version, author_kind)
  values (d.id, 1, d.draft, coalesce((d.draft ->> 'schema_version')::integer, 1),
          d.draft ->> 'catalog_version', 'customer')
  returning id into v_version_id;

  update public.designs
     set state = 'submitted', draft = null, session_token_hash = null, expires_at = null,
         current_version_id = v_version_id
   where id = d.id;

  insert into public.quotation_requests
    (design_id, submitted_version_id, customer_name, phone, email, customer_notes, idempotency_key)
  values (d.id, v_version_id, p_customer_name, p_phone, p_email, p_customer_notes, p_idempotency_key)
  returning * into r;

  insert into public.request_events (request_id, to_status) values (r.id, 'new');

  return query select r.id, r.reference;
end;
$$;

revoke execute on function public.submit_design_request(uuid, text, integer, text, text, text, text, text)
  from public, anon, authenticated;
grant execute on function public.submit_design_request(uuid, text, integer, text, text, text, text, text)
  to service_role;

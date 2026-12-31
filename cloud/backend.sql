-- Run once as database owner after creating the private LOGIN role worldsync_service.
-- This role belongs solely to the web backend and trusted verification worker.
begin;
grant usage on schema worldsync to worldsync_service;
grant select, update(data) on worldsync.worlds to worldsync_service;
grant select, insert on worldsync.audit_events to worldsync_service;
grant usage on all sequences in schema worldsync to worldsync_service;
create policy service_read on worldsync.worlds for select to worldsync_service using (true);
create policy service_write on worldsync.worlds for update to worldsync_service using (id=1) with check (id=1);
create policy service_audit_read on worldsync.audit_events for select to worldsync_service using (true);
create policy service_audit_append on worldsync.audit_events for insert to worldsync_service with check (true);
grant select, insert, delete on worldsync.pack_parts to worldsync_service;
create policy pack_service on worldsync.pack_parts for all to worldsync_service using (true) with check (true);
commit;

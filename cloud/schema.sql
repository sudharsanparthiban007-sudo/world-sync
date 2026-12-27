begin;
create schema if not exists worldsync;
revoke all on schema worldsync from public;
create table if not exists worldsync.worlds (
 id int primary key check(id=1),
 data jsonb not null,
 generation bigint generated always as ((data->>'generation')::bigint) stored,
 current_revision bigint generated always as ((data->>'rev')::bigint) stored,
 state text generated always as (data->>'state') stored,
 check ((data->>'state'='Idle') = (data->>'session' is null))
);
insert into worldsync.worlds values(1,'{"name":"Friends SMP","state":"Idle","rev":0,"generation":0,"session":null,"members":{},"devices":{},"codes":{},"rates":{},"history":{},"commands":{},"uploads":{},"receipts":{},"settings":{"version":"1.26.66.1","port":19132,"allow":[],"bans":[],"difficulty":"normal","maxPlayers":10,"viewDistance":8,"rules":{}}}') on conflict do nothing;
create table if not exists worldsync.audit_events(
 seq bigint generated always as identity primary key, actor text, action text, target text, result text, time timestamptz default now()
);
alter table worldsync.worlds enable row level security;
alter table worldsync.audit_events enable row level security;
revoke all on all tables in schema worldsync from public;
commit;

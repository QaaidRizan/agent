-- Additive only. Chat history and approvals are private API data, not callable tools.
create table app.agent_chats (
    id                uuid primary key default gen_random_uuid(),
    client_id         uuid not null,
    agent_id          uuid not null,
    owner_id          uuid not null, -- server-resolved identity, including the local dev actor
    title             text not null check (length(btrim(title)) between 1 and 120),
    created_at        timestamptz not null default now(),
    updated_at        timestamptz not null default now(),
    archived_at       timestamptz,
    pending_id        uuid unique,
    pending_payload   jsonb,
    pending_expires_at timestamptz,
    foreign key (agent_id, client_id) references app.agents(id, client_id) on delete cascade,
    unique (id, client_id, agent_id, owner_id),
    constraint agent_chat_pending_check check (
      (pending_id is null and pending_payload is null and pending_expires_at is null)
      or (archived_at is null and pending_id is not null and pending_payload is not null
          and pending_expires_at is not null and jsonb_typeof(pending_payload) = 'object'
          and pending_payload ? 'description'
          and jsonb_typeof(pending_payload -> 'description') = 'string'
          and length(btrim(pending_payload ->> 'description')) between 1 and 1000
          and octet_length(pending_payload::text) <= 20480)
    )
);
create index agent_chats_owner_updated_idx
    on app.agent_chats (client_id, agent_id, owner_id, updated_at desc, id desc);
create index agent_chats_archive_idx on app.agent_chats (archived_at)
    where archived_at is not null;

-- A turn is reserved and committed before entering runtime. A retry never replaces a turn.
create table app.agent_chat_turns (
    id               uuid primary key default gen_random_uuid(),
    client_id        uuid not null,
    agent_id         uuid not null,
    owner_id         uuid not null,
    chat_id          uuid not null,
    seq              integer not null check (seq between 1 and 100),
    request_id       uuid not null,
    fingerprint      text not null check (length(fingerprint) = 64),
    state            text not null check (state in ('running','completed','uncertain')),
    user_text        text not null check (length(user_text) between 1 and 4000),
    created_at       timestamptz not null default now(),
    assistant_id     uuid unique,
    assistant_text   text,
    finished_at      timestamptz,
    run_id           uuid,
    decision         text,
    proposal_id      uuid,
    foreign key (chat_id, client_id, agent_id, owner_id)
        references app.agent_chats(id, client_id, agent_id, owner_id) on delete cascade,
    foreign key (run_id, agent_id, client_id)
        references app.runs(id, agent_id, client_id) on delete restrict,
    unique (chat_id, seq),
    unique (chat_id, request_id),
    constraint agent_chat_turn_decision_check check (
        (decision is null and proposal_id is null)
        or (decision is not null and decision in ('approve','decline') and proposal_id is not null)
    ),
    constraint agent_chat_turn_result_check check (
        (state = 'running' and finished_at is null and assistant_id is null
           and assistant_text is null and run_id is null)
        or (state <> 'running' and finished_at is not null and assistant_id is not null
           and assistant_text is not null and length(assistant_text) between 1 and 4000)
    )
);
create unique index agent_chat_one_active_idx on app.agent_chat_turns(chat_id)
    where state = 'running';
create unique index agent_chat_one_decision_idx on app.agent_chat_turns(proposal_id)
    where proposal_id is not null;
create index agent_chat_turn_run_idx on app.agent_chat_turns(run_id) where run_id is not null;
alter table app.agent_chats enable row level security;
alter table app.agent_chat_turns enable row level security;
revoke all on app.agent_chats, app.agent_chat_turns from public, anon, authenticated;

comment on column app.agent_chats.pending_payload is
    'Single-use validated server-side proposal. Never accept this data from chat clients.';

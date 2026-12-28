create table if not exists jobs(
    id text primary key, request_id text unique not null, signature text not null,
    kind text not null, payload jsonb not null, priority int not null check(priority between 0 and 4),
    state text not null default 'queued' check(state in ('queued','running','succeeded','failed','cancelled','expired')),
    progress int not null default 0 check(progress between 0 and 100),
    stage text not null default '等待执行', owner text, lease_until timestamptz,
    attempt int not null default 0, cancel_requested boolean not null default false,
    created timestamptz not null default now(), started timestamptz, finished timestamptz,
    archived boolean not null default false, expires timestamptz, error text, summary jsonb
);
create unique index if not exists qm_active_request on jobs(signature) where state in ('queued','running');
create index if not exists qm_dispatch on jobs(priority,created) where state='queued';
create table if not exists journal(
    seq bigserial primary key, job_id text not null references jobs(id),
    event_at timestamptz not null default now(),message text not null
);
create index if not exists qm_journal on journal(job_id,seq);
create table if not exists workers(name text primary key,heartbeat timestamptz not null);
create table if not exists records(
    kind text not null, id text not null, rev integer not null default 1, body jsonb not null,
    created timestamptz not null default now(), updated timestamptz not null default now(),
    primary key(kind,id)
);
create table if not exists papers(
    id text primary key,title text not null,kind text not null,metadata jsonb not null,checksum text not null unique,
    created timestamptz not null default now()
);
create table if not exists passages(
    paper text not null references papers(id) on delete cascade,
    page int not null,part int not null,content text not null, terms tsvector not null,
    primary key(paper,page,part)
);
create index if not exists qm_terms on passages using gin(terms);
create table if not exists accounts(
    id text primary key,name text not null, state text not null check(state in ('active','paused','stopped')),
    revision int not null default 1, spec jsonb not null, book jsonb not null, created timestamptz not null default now(),
    updated timestamptz not null default now()
);
create table if not exists statements(
    account text not null references accounts(id),trade_day date not null,version text not null,
    journal jsonb not null, primary key(account,trade_day)
);
create table if not exists sessions(
    token_hash text primary key, kind text not null, expires timestamptz not null
);

alter table passages add column if not exists embedding bytea;
alter table accounts add column if not exists mode text not null default 'normal';
create table if not exists account_events(
    seq bigserial primary key,account text not null references accounts(id),
    event_at timestamptz not null default now(),effective_after date not null,action text not null,
    revision int not null,context jsonb not null
);
create index if not exists qm_paper_history on account_events(account,seq);

alter table accounts add column if not exists auto_settle boolean not null default false;
alter table accounts add column if not exists legs jsonb not null default '{}';
alter table accounts add column if not exists origin text;
create index if not exists qm_auto_accounts on accounts(auto_settle) where auto_settle and state<>'stopped';

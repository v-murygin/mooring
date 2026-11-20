-- workflow-murygin core schema.
-- Idempotent: every statement is CREATE ... IF NOT EXISTS. Additive from day one: a later
-- column is `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` appended at the end of this file,
-- never an edit to a CREATE body, because the CREATE never re-runs against a deployed database.

CREATE TABLE IF NOT EXISTS machines (
  id               serial PRIMARY KEY,
  name             text UNIQUE NOT NULL,
  hostname         text,
  state            text NOT NULL CHECK (state IN ('pairing','active','removed')),
  pair_code_sha256 text,
  pair_expires_at  timestamptz,
  token_sha256     text UNIQUE,
  has_watchdog     boolean NOT NULL DEFAULT false,
  agent_version    text,
  cswap_version    text,
  boot_time        timestamptz,
  roots            jsonb NOT NULL DEFAULT '[]',
  recent_folders   jsonb NOT NULL DEFAULT '[]',
  accounts         jsonb NOT NULL DEFAULT '[]',
  cswap_auto       boolean,
  created_at       timestamptz NOT NULL DEFAULT now(),
  last_seen_at     timestamptz
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_machines_pair_code
  ON machines (pair_code_sha256) WHERE pair_code_sha256 IS NOT NULL;

CREATE TABLE IF NOT EXISTS sessions (
  id                serial PRIMARY KEY,
  machine_id        int NOT NULL REFERENCES machines(id),
  origin            text NOT NULL CHECK (origin IN ('platform','local','external')),
  title             text,
  cwd               text NOT NULL,
  model             text,
  effort            text,
  permission_mode   text,
  claude_session_id text,
  claude_pid        int,
  claude_pid_start  timestamptz,
  tmux_name         text,
  pane_pid          int,
  generation        int NOT NULL DEFAULT 0,
  state             text NOT NULL
                    CHECK (state IN ('starting','running','needs_input','idle','ended')),
  needs_input_kind  text,
  markers           jsonb NOT NULL DEFAULT '[]',
  end_reason        text,
  exit_status       int,
  last_error        text,
  report            text,
  report_status     text,
  report_attachments jsonb,
  meta              jsonb NOT NULL DEFAULT '{}',
  created_by        text NOT NULL,
  created_at        timestamptz NOT NULL DEFAULT now(),
  start_result_at   timestamptz,
  last_activity_at  timestamptz,
  ended_at          timestamptz,
  prompted          boolean NOT NULL DEFAULT false
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_sessions_external_pid
  ON sessions (machine_id, claude_pid, claude_pid_start) WHERE origin = 'external';
CREATE INDEX IF NOT EXISTS idx_sessions_live
  ON sessions (machine_id) WHERE state <> 'ended';

-- Append-only.
CREATE TABLE IF NOT EXISTS session_events (
  id         bigserial PRIMARY KEY,
  event_id   uuid UNIQUE NOT NULL,
  session_id int NOT NULL REFERENCES sessions(id),
  type       text NOT NULL,
  at         timestamptz NOT NULL,
  payload    jsonb
);

CREATE INDEX IF NOT EXISTS idx_session_events_session ON session_events (session_id, at);

CREATE TABLE IF NOT EXISTS machine_commands (
  id           uuid PRIMARY KEY,
  machine_id   int NOT NULL REFERENCES machines(id),
  session_id   int REFERENCES sessions(id),
  type         text NOT NULL CHECK (type IN ('start','stop','resume','switch_account','list_dir')),
  args         jsonb NOT NULL,
  status       text NOT NULL DEFAULT 'pending'
               CHECK (status IN ('pending','claimed','done','failed','expired')),
  requested_by text NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  claimed_at   timestamptz,
  finished_at  timestamptz,
  result       jsonb,
  late_result  jsonb,
  detail       text
);

CREATE INDEX IF NOT EXISTS idx_machine_commands_open
  ON machine_commands (machine_id, created_at) WHERE status IN ('pending','claimed');

-- The outbox. A notification is not a session event: nothing mirrors a delivery elsewhere.
-- `callbacks` is the answer buttons [{text, data}]; `buttons` the link buttons.
CREATE TABLE IF NOT EXISTS notifications (
  id                  serial PRIMARY KEY,
  session_id          int REFERENCES sessions(id),
  title               text NOT NULL,
  text                text NOT NULL,
  facts               jsonb NOT NULL DEFAULT '[]',
  buttons             jsonb NOT NULL DEFAULT '[]',
  callbacks           jsonb NOT NULL DEFAULT '[]',
  silent              boolean NOT NULL DEFAULT false,
  dedupe_key          text,
  source              text NOT NULL DEFAULT 'platform',
  telegram_message_id bigint,
  created_at          timestamptz NOT NULL DEFAULT now(),
  claimed_at          timestamptz,
  delivered_at        timestamptz
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_notifications_dedupe_key
  ON notifications (dedupe_key) WHERE dedupe_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_notifications_undelivered
  ON notifications (id) WHERE delivered_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_notifications_telegram_message
  ON notifications (telegram_message_id) WHERE telegram_message_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS watchdog_heartbeat (
  machine_id int PRIMARY KEY REFERENCES machines(id),
  at         timestamptz NOT NULL DEFAULT now(),
  version    text NOT NULL,
  pid        int NOT NULL,
  state      jsonb NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS watchdog_commands (
  id           serial PRIMARY KEY,
  machine_id   int NOT NULL REFERENCES machines(id),
  command      text NOT NULL CHECK (command IN ('start','stop','restart','update')),
  args         jsonb NOT NULL DEFAULT '{}',
  requested_by text NOT NULL,
  requested_at timestamptz NOT NULL DEFAULT now(),
  status       text NOT NULL DEFAULT 'pending'
               CHECK (status IN ('pending','claimed','done','failed','expired')),
  claimed_at   timestamptz,
  finished_at  timestamptz,
  detail       text
);

-- At most one pending row per machine and command.
CREATE UNIQUE INDEX IF NOT EXISTS uq_watchdog_pending
  ON watchdog_commands (machine_id, command) WHERE status = 'pending';

-- Append-only.
CREATE TABLE IF NOT EXISTS watchdog_events (
  id         serial PRIMARY KEY,
  machine_id int NOT NULL REFERENCES machines(id),
  at         timestamptz NOT NULL DEFAULT now(),
  actor      text NOT NULL,
  type       text NOT NULL,
  command_id int REFERENCES watchdog_commands(id),
  payload    jsonb
);

-- A row Telegram refuses for good. Claim never offers it again; it stays undelivered.
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS refused_at timestamptz;

-- `machines.accounts` is the heartbeat's accounts object as the agent sent it,
-- `{active, accounts, auto_running}`, and NULL until its first report. The served
-- `cswap_auto` is read from its `auto_running`, so no column holds a second copy.
ALTER TABLE machines ALTER COLUMN accounts DROP NOT NULL;
ALTER TABLE machines ALTER COLUMN accounts DROP DEFAULT;
ALTER TABLE machines DROP COLUMN IF EXISTS cswap_auto;

-- The highest marker id a session has handed out; ids are never reused, so a stale answer
-- button can never match a newer dialog.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS marker_seq int NOT NULL DEFAULT 0;

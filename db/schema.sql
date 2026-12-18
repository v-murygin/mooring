-- Mooring core schema.
-- Idempotent: every statement is CREATE ... IF NOT EXISTS. Once a database is deployed, a later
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
  -- The heartbeat's accounts as the agent sent them: one list for every agent, each entry
  -- `{agent, id, label, active, signed_in, usage}`, and NULL until its first report.
  accounts         jsonb,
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
  -- The highest marker id the session has handed out; ids are never reused, so a stale
  -- answer button can never match a newer dialog.
  marker_seq        int NOT NULL DEFAULT 0,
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
CREATE INDEX IF NOT EXISTS idx_machine_commands_session
  ON machine_commands (session_id, created_at);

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
  delivered_at        timestamptz,
  -- A row Telegram refuses for good. Claim never offers it again; it stays undelivered.
  refused_at          timestamptz
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_notifications_dedupe_key
  ON notifications (dedupe_key) WHERE dedupe_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_notifications_undelivered
  ON notifications (id) WHERE delivered_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_notifications_telegram_message
  ON notifications (telegram_message_id) WHERE telegram_message_id IS NOT NULL;

-- An "Other..." force-reply prompt Telegram sent for a question: a reply to it types free text
-- into that question's dialog.
CREATE TABLE IF NOT EXISTS telegram_prompts (
  telegram_message_id bigint PRIMARY KEY,
  session_id          int NOT NULL REFERENCES sessions(id),
  marker_id           int NOT NULL,
  created_at          timestamptz NOT NULL DEFAULT now()
);

-- The owner's Telegram notification settings, one row: `{quiet, kinds, watching}` (tgsettings.py).
CREATE TABLE IF NOT EXISTS telegram_settings (
  id         int PRIMARY KEY CHECK (id = 1),
  settings   jsonb NOT NULL DEFAULT '{}',
  updated_at timestamptz NOT NULL DEFAULT now()
);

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

-- Added after the first deploy.

-- The notice's kind (notify.Notice.kind, or the scheduler's machine_down / machine_back); NULL for
-- a row written before it and for sources that set none, which read as normal.
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS kind text;
-- A row its kind's setting turned off: claim marks it delivered and suppressed, never sends it.
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS suppressed_at timestamptz;
-- The content the owner asked for (a question, a report's summary), shown apart from the
-- meaning line in `text`.
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS quote text;

-- Archive, fork, worktree, push
-- Archive: only an ended session is archived; a resume clears it.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS archived_at timestamptz;
CREATE INDEX IF NOT EXISTS idx_sessions_archived ON sessions (archived_at)
  WHERE archived_at IS NOT NULL;

-- Fork: the session this one was forked from.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS forked_from int REFERENCES sessions(id);

-- Worktree: {path, branch, repo}, plus removed_at once removed.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS worktree jsonb;

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'machine_commands_type_check'
                 AND pg_get_constraintdef(oid) LIKE '%worktree_remove%') THEN
    ALTER TABLE machine_commands DROP CONSTRAINT IF EXISTS machine_commands_type_check;
    ALTER TABLE machine_commands ADD CONSTRAINT machine_commands_type_check CHECK (type IN
      ('start','stop','resume','switch_account','list_dir','worktree_remove'));
  END IF;
END $$;

-- Web push: one row per subscribed browser; notifications get a second, independent
-- consumer (the panel's sender) with its own lease and done markers.
CREATE TABLE IF NOT EXISTS push_subscriptions (
  id           serial PRIMARY KEY,
  endpoint     text UNIQUE NOT NULL,
  p256dh       text NOT NULL,
  auth         text NOT NULL,
  label        text,
  created_at   timestamptz NOT NULL DEFAULT now(),
  last_ok_at   timestamptz,
  failures     int NOT NULL DEFAULT 0
);
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS push_claimed_at timestamptz;
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS push_done_at timestamptz;
CREATE INDEX IF NOT EXISTS idx_notifications_push_due ON notifications (id)
  WHERE push_done_at IS NULL;

-- Schedules
-- Scheduled tasks: a session started on a machine at a set time or on a recurrence. The
-- prompt is owner text, as a `start` command's prompt is. `recurrence` is a recurrence.py rule
-- in local wall time of `tz`; `next_run_at` is NULL while paused, deleted or done.
CREATE TABLE IF NOT EXISTS schedules (
  id               serial PRIMARY KEY,
  name             text NOT NULL,
  machine_id       int NOT NULL REFERENCES machines(id),
  cwd              text NOT NULL,
  prompt           text NOT NULL,
  title            text,
  model            text NOT NULL,
  effort           text NOT NULL,
  permission_mode  text NOT NULL,
  switch_to        int,
  worktree         boolean NOT NULL DEFAULT false,
  recurrence       jsonb NOT NULL,
  tz               text NOT NULL DEFAULT 'America/New_York',
  anchor_at        timestamptz NOT NULL DEFAULT now(),
  overlap          text NOT NULL DEFAULT 'skip' CHECK (overlap IN ('skip','wait','parallel')),
  catch_up_minutes int NOT NULL DEFAULT 720 CHECK (catch_up_minutes BETWEEN 0 AND 2880),
  enabled          boolean NOT NULL DEFAULT true,
  next_run_at      timestamptz,
  created_by       text NOT NULL,
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  deleted_at       timestamptz
);
CREATE INDEX IF NOT EXISTS idx_schedules_due ON schedules (next_run_at)
  WHERE enabled AND deleted_at IS NULL;

-- One row per due (or manual run): unique on (schedule_id, due_at), so a re-run tick never
-- starts a due twice; at most one `waiting` run per schedule.
CREATE TABLE IF NOT EXISTS schedule_runs (
  id          bigserial PRIMARY KEY,
  schedule_id int NOT NULL REFERENCES schedules(id),
  due_at      timestamptz NOT NULL,
  manual      boolean NOT NULL DEFAULT false,
  status      text NOT NULL CHECK (status IN
              ('waiting','started','skipped','missed','failed','cancelled')),
  reason      text,
  session_id  int REFERENCES sessions(id),
  created_at  timestamptz NOT NULL DEFAULT now(),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (schedule_id, due_at)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_schedule_runs_waiting ON schedule_runs (schedule_id)
  WHERE status = 'waiting';
CREATE INDEX IF NOT EXISTS idx_schedule_runs_schedule ON schedule_runs (schedule_id, due_at DESC);

-- The schedule a session was started by.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS schedule_id int REFERENCES schedules(id);

-- Telegram: the owner's own bot, set up in the panel. One row; its existence means a bot was
-- configured here once, so the service's env pair is never used again. `token_enc` is the one
-- encrypted secret in the database: nonce(12) || ciphertext || tag, AES-256-GCM, key in core's
-- env (wm_core/secrets.py).
CREATE TABLE IF NOT EXISTS telegram_bot (
  id              int PRIMARY KEY CHECK (id = 1),
  state           text NOT NULL CHECK (state IN ('active','removed')),
  source          text NOT NULL CHECK (source IN ('panel','env_import')),
  bot_id          bigint,
  username        text,
  token_enc       bytea,
  token_sha256    text,
  version         int NOT NULL DEFAULT 1,
  status          jsonb,
  updated_at      timestamptz NOT NULL DEFAULT now()
);
-- The private chats linked to the bot; each has the owner's full control.
CREATE TABLE IF NOT EXISTS telegram_chats (
  chat_id    bigint PRIMARY KEY,
  title      text NOT NULL,
  muted      boolean NOT NULL DEFAULT false,
  linked_at  timestamptz NOT NULL DEFAULT now(),
  linked_by  text NOT NULL
);
-- One-time link codes, stored only as sha256. A replaced code is kept, expired, for an hour so
-- the per-chat hourly cap counts it.
CREATE TABLE IF NOT EXISTS telegram_link_codes (
  code_sha256 text PRIMARY KEY,
  chat_id     bigint NOT NULL,
  title       text NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  expires_at  timestamptz NOT NULL
);
-- The one chat a notice is for (link, unlink, test); NULL is every linked chat.
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS chat_id bigint;
-- Connect requests: a Mac asks to connect and the owner approves it in the panel. Only the
-- sha256 of the Mac's secret is stored; "expired" is derived from `expires_at`, never stored.
CREATE TABLE IF NOT EXISTS join_requests (
  id            uuid PRIMARY KEY,
  name          text NOT NULL,
  hostname      text NOT NULL,
  agent_version text NOT NULL,
  secret_sha256 text UNIQUE NOT NULL,
  fingerprint   text NOT NULL,
  state         text NOT NULL CHECK (state IN ('pending','approved','claimed','denied','cancelled')),
  machine_id    int REFERENCES machines(id),
  created_at    timestamptz NOT NULL DEFAULT now(),
  expires_at    timestamptz NOT NULL,
  decided_at    timestamptz,
  decided_by    text,
  claim_until   timestamptz
);
CREATE INDEX IF NOT EXISTS ix_join_requests_open ON join_requests (expires_at)
  WHERE state = 'pending';

-- One message per action: the rows of one thread are the steps of one action, sent as one
-- Telegram message edited in place. Claim takes the newest undelivered step of a thread and
-- suppresses the older ones.
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS thread_key text;
ALTER TABLE notifications ADD COLUMN IF NOT EXISTS thread_step text
  CHECK (thread_step IS NULL OR thread_step IN ('first','progress','final_ok','final_fail'));
CREATE INDEX IF NOT EXISTS idx_notifications_thread ON notifications (thread_key, id)
  WHERE thread_key IS NOT NULL;
-- The watchdog's one-line reason for a failed command; NULL from a watchdog that sends none.
ALTER TABLE watchdog_commands ADD COLUMN IF NOT EXISTS summary text;

-- Deliveries: one per chat a notice goes to (every linked chat that is not muted, or the one chat
-- the notice names), made with the notice. The outbox lease lives here; the notice's own
-- delivered_at and telegram_message_id stay for the rows written before.
CREATE TABLE IF NOT EXISTS notification_deliveries (
  notification_id     int NOT NULL REFERENCES notifications(id),
  chat_id             bigint NOT NULL,
  telegram_message_id bigint,
  claimed_at          timestamptz,
  delivered_at        timestamptz,
  suppressed_at       timestamptz,
  refused_at          timestamptz,
  PRIMARY KEY (notification_id, chat_id)
);
CREATE INDEX IF NOT EXISTS idx_deliveries_open ON notification_deliveries (notification_id)
  WHERE delivered_at IS NULL AND refused_at IS NULL;
CREATE INDEX IF NOT EXISTS idx_deliveries_message ON notification_deliveries
  (chat_id, telegram_message_id) WHERE telegram_message_id IS NOT NULL;
-- Telegram message ids are per chat, so a prompt is keyed on the chat and the message. The key
-- moves once every row has its chat (a fresh table at once; a live one after the import).
ALTER TABLE telegram_prompts ADD COLUMN IF NOT EXISTS chat_id bigint;
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'telegram_prompts_pkey'
             AND pg_get_constraintdef(oid) = 'PRIMARY KEY (telegram_message_id)')
     AND NOT EXISTS (SELECT 1 FROM telegram_prompts WHERE chat_id IS NULL) THEN
    ALTER TABLE telegram_prompts DROP CONSTRAINT telegram_prompts_pkey;
    ALTER TABLE telegram_prompts ADD PRIMARY KEY (chat_id, telegram_message_id);
  END IF;
END $$;
-- A chat's deliveries, for the panel's "refusing" check.
CREATE INDEX IF NOT EXISTS idx_deliveries_chat ON notification_deliveries (chat_id, notification_id);
-- The Telegram topic of a session in a linked chat: ids only. Made when the session's first
-- notice reaches the chat or the owner opens its topic from the card. Dropped when the chat is
-- unlinked, the bot is replaced or removed, the topic is found gone, or the archived session's
-- topic is deleted.
CREATE TABLE IF NOT EXISTS telegram_topics (
  chat_id bigint NOT NULL,
  session_id int NOT NULL REFERENCES sessions(id),
  message_thread_id bigint NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (chat_id, session_id),
  UNIQUE (chat_id, message_thread_id)
);
CREATE INDEX IF NOT EXISTS idx_telegram_topics_session ON telegram_topics (session_id);
-- The heartbeat's power object as the agent sent it, `{lid, sleep_disabled, dark_wake}`, and
-- NULL until its first report or when the agent could not read it. Core reads a silent Mac
-- whose last beat had the lid closed with sleep allowed, or came from a dark wake, as asleep.
ALTER TABLE machines ADD COLUMN IF NOT EXISTS power jsonb;

-- The session's pull request as the agent read it with gh,
-- `{number, url, state, checks, conflict, review}`, NULL when its branch has none or none was
-- read yet; an ended session keeps its last value.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS pr jsonb;
-- Names that say what a field is for, for every agent: the session id, pid and pid start of the
-- agent's process; no `local` origin; Mooring's own mode names (ask, auto_edit, plan, auto,
-- allowed_only, full) in place of Claude's. One DO block, so each step runs once and a second
-- apply changes nothing.
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'sessions' AND column_name = 'claude_session_id') THEN
    ALTER TABLE sessions RENAME COLUMN claude_session_id TO agent_session_id;
    ALTER TABLE sessions RENAME COLUMN claude_pid TO agent_pid;
    ALTER TABLE sessions RENAME COLUMN claude_pid_start TO agent_pid_start;
  END IF;
  UPDATE sessions SET origin = 'external' WHERE origin = 'local';
  -- Replacing the constraint rescans the table, so only when it is missing or still names `local`.
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conrelid = 'sessions'::regclass AND conname = 'sessions_origin_check'
                   AND pg_get_constraintdef(oid) NOT LIKE '%''local''%') THEN
    ALTER TABLE sessions DROP CONSTRAINT IF EXISTS sessions_origin_check;
    ALTER TABLE sessions ADD CONSTRAINT sessions_origin_check
      CHECK (origin IN ('platform','external'));
  END IF;
  UPDATE sessions SET permission_mode = CASE permission_mode
    WHEN 'manual' THEN 'ask' WHEN 'acceptEdits' THEN 'auto_edit'
    WHEN 'dontAsk' THEN 'allowed_only' WHEN 'bypassPermissions' THEN 'full'
    ELSE permission_mode END
    WHERE permission_mode IN ('manual', 'acceptEdits', 'dontAsk', 'bypassPermissions');
  UPDATE schedules SET permission_mode = CASE permission_mode
    WHEN 'manual' THEN 'ask' WHEN 'acceptEdits' THEN 'auto_edit'
    WHEN 'dontAsk' THEN 'allowed_only' WHEN 'bypassPermissions' THEN 'full'
    ELSE permission_mode END
    WHERE permission_mode IN ('manual', 'acceptEdits', 'dontAsk', 'bypassPermissions');
END $$;
-- After the rename: a CREATE INDEX that names a column fails once the column is renamed, even
-- when the index exists. An old database carries its index over the rename.
CREATE UNIQUE INDEX IF NOT EXISTS uq_sessions_external_pid
  ON sessions (machine_id, agent_pid, agent_pid_start) WHERE origin = 'external';
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS agent text NOT NULL DEFAULT 'claude';
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS capabilities jsonb;
ALTER TABLE schedules ADD COLUMN IF NOT EXISTS agent text NOT NULL DEFAULT 'claude';
-- A schedule names the account its runs start on, as a session does: `account` replaces
-- `switch_to`. `machines.agents` is what the Mac's agents reported (name, version, sign-in, models
-- and their efforts); `sessions.account` is the cswap account number a session runs on.
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_schema = current_schema() AND table_name = 'schedules'
               AND column_name = 'switch_to') THEN
    ALTER TABLE schedules RENAME COLUMN switch_to TO account;
  END IF;
END $$;
ALTER TABLE machines ADD COLUMN IF NOT EXISTS agents jsonb;
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS account int;
-- The name the session's agent gave its conversation (`agent.title`); `title` is the owner's
-- own name, from the start or a rename, and wins where both are set.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS agent_title text;

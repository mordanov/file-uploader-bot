# Gmail Environment and Persistence Configuration

## Goal

Define a single, reviewable configuration contract for adding Gmail polling, translation, and read-only Gmail MCP search to the existing `file-uploader-bot`.

The feature remains part of the current Telegram service. The design introduces no separate Gmail service, independent bot, unofficial MCP server, or second PostgreSQL server.

## Approved Decisions

- The bot reads bare runtime variables such as `GMAIL_ENABLED`; `web-folders` supplies them from `FILE_UPLOADER_BOT_*` variables in its shared `.env`.
- Gmail OAuth refresh tokens are direct environment secrets, with one variable per mailbox.
- The initial mailboxes use stable IDs `vera` and `tamara`.
- All forwarded email and Gmail search access are restricted to one `GMAIL_NOTIFICATION_CHAT_ID`.
- Gmail search is invoked explicitly with `/gmail <query>`.
- The bot uses the shared PostgreSQL 18 service in `web-folders`, with a dedicated `file_uploader_bot` database and role.
- A new mailbox requires application configuration and Compose forwarding entries, but no application-code change.
- The first poll establishes a baseline and forwards no historical email.
- Gmail translation and MCP search share one `OPENAI_MODEL`.

## Configuration Layers

### Runtime variables

These are read by the bot process and belong in the bot's local `.env`. The production Compose service maps shared-deployment variables into these names.

| Variable | Requirement | Default or format | Purpose |
|---|---|---|---|
| `BOT_TOKEN` | Always | Non-empty secret | Telegram bot token |
| `ARCHIVE_URL` | Always | URL | Existing archive upload endpoint |
| `ARCHIVE_FOLDER_ID` | Always | Numeric ID | Existing archive destination |
| `ARCHIVE_API_KEY` | Optional | Secret | Existing archive authorization |
| `TG_LOCAL_SERVER` | Production-recommended | URL; empty locally | Telegram Bot API server used for large downloads |
| `TELEGRAM_API_ID` | Backfill only | Numeric ID | Telethon backfill credential |
| `TELEGRAM_API_HASH` | Backfill only | Secret | Telethon backfill credential |
| `TELEGRAM_SESSION` | Backfill only | `backfill_session` | Path prefix for the persisted Telethon session |
| `OPENAI_API_KEY` | When Gmail is enabled | Secret | Translation, Gmail MCP search, and existing OpenAI features |
| `OPENAI_MODEL` | When Gmail is enabled | Model identifier | Shared Gmail translation/search model |
| `DATABASE_URL` | When Gmail is enabled | PostgreSQL URL | Persistent Gmail and Telegram language state |
| `GMAIL_ENABLED` | Optional | `false` | Master Gmail feature switch |
| `GMAIL_ACCOUNTS` | When Gmail is enabled | `vera,tamara` | Comma-separated stable mailbox IDs |
| `GMAIL_CLIENT_ID` | When Gmail is enabled | OAuth client ID | Shared Google OAuth client |
| `GMAIL_CLIENT_SECRET` | When Gmail is enabled | Secret | Shared Google OAuth client secret |
| `GMAIL_VERA_EMAIL` | When `vera` is configured | Email address | Vera mailbox identity |
| `GMAIL_VERA_REFRESH_TOKEN` | When `vera` is configured | Secret | Vera user-delegated refresh token |
| `GMAIL_TAMARA_EMAIL` | When `tamara` is configured | Email address | Tamara mailbox identity |
| `GMAIL_TAMARA_REFRESH_TOKEN` | When `tamara` is configured | Secret | Tamara user-delegated refresh token |
| `GMAIL_POLL_INTERVAL_SECONDS` | Optional | `60` | INBOX polling interval |
| `GMAIL_NOTIFICATION_CHAT_ID` | When Gmail is enabled | Telegram chat ID | Sole email delivery and Gmail search chat |
| `GMAIL_MCP_ENABLED` | Optional | `true` | Enables `/gmail` natural-language search |
| `GMAIL_MCP_SERVER_URL` | When MCP is enabled | `https://gmailmcp.googleapis.com/mcp/v1` | Official Gmail MCP endpoint |
| `EMAIL_SOURCE_LANGUAGE` | Optional | `es`; `en`, `ru`, or `es` | Expected language of original email bodies |

The checked-in bot `.env.example` contains placeholders only. Real mailbox addresses are operational configuration, not constants in source code.

### Shared deployment variables

These belong in `web-folders/.env` and retain the existing service prefix:

| Shared variable | Runtime mapping |
|---|---|
| `FILE_UPLOADER_BOT_BOT_TOKEN` | `BOT_TOKEN` |
| `FILE_UPLOADER_BOT_ARCHIVE_URL` | `ARCHIVE_URL` |
| `FILE_UPLOADER_BOT_ARCHIVE_FOLDER_ID` | `ARCHIVE_FOLDER_ID` |
| `FILE_UPLOADER_BOT_OPENAI_API_KEY` | `OPENAI_API_KEY` |
| `FILE_UPLOADER_BOT_OPENAI_MODEL` | `OPENAI_MODEL` |
| `FILE_UPLOADER_BOT_GMAIL_ENABLED` | `GMAIL_ENABLED` |
| `FILE_UPLOADER_BOT_GMAIL_ACCOUNTS` | `GMAIL_ACCOUNTS` |
| `FILE_UPLOADER_BOT_GMAIL_CLIENT_ID` | `GMAIL_CLIENT_ID` |
| `FILE_UPLOADER_BOT_GMAIL_CLIENT_SECRET` | `GMAIL_CLIENT_SECRET` |
| `FILE_UPLOADER_BOT_GMAIL_VERA_EMAIL` | `GMAIL_VERA_EMAIL` |
| `FILE_UPLOADER_BOT_GMAIL_VERA_REFRESH_TOKEN` | `GMAIL_VERA_REFRESH_TOKEN` |
| `FILE_UPLOADER_BOT_GMAIL_TAMARA_EMAIL` | `GMAIL_TAMARA_EMAIL` |
| `FILE_UPLOADER_BOT_GMAIL_TAMARA_REFRESH_TOKEN` | `GMAIL_TAMARA_REFRESH_TOKEN` |
| `FILE_UPLOADER_BOT_GMAIL_POLL_INTERVAL_SECONDS` | `GMAIL_POLL_INTERVAL_SECONDS` |
| `FILE_UPLOADER_BOT_GMAIL_NOTIFICATION_CHAT_ID` | `GMAIL_NOTIFICATION_CHAT_ID` |
| `FILE_UPLOADER_BOT_GMAIL_MCP_ENABLED` | `GMAIL_MCP_ENABLED` |
| `FILE_UPLOADER_BOT_GMAIL_MCP_SERVER_URL` | `GMAIL_MCP_SERVER_URL` |
| `FILE_UPLOADER_BOT_EMAIL_SOURCE_LANGUAGE` | `EMAIL_SOURCE_LANGUAGE` |

`TG_LOCAL_SERVER` remains a Compose literal for the internal `telegram-bot-api` service. `ARCHIVE_API_KEY` remains mapped from the existing shared `ARCHIVE_SORTOUT_API_KEY`.

The shared database values are:

- `FILE_UPLOADER_BOT_POSTGRES_DB=file_uploader_bot`
- `FILE_UPLOADER_BOT_POSTGRES_USER=file_uploader_bot_user`
- `FILE_UPLOADER_BOT_POSTGRES_PASSWORD=<secret>`

`sites.yaml` will name these variables in the bot's `db` block. `recipes-db`, `db-password-sync`, and the bot service will use the same values. Compose constructs `DATABASE_URL` with `postgresql+asyncpg` and host `recipes-db`; there is no `FILE_UPLOADER_BOT_DATABASE_URL` in the shared `.env`.

## Startup Validation

When `GMAIL_ENABLED=false`, Gmail configuration is ignored and the current upload-only bot remains valid without Gmail, OpenAI, or PostgreSQL settings.

When `GMAIL_ENABLED=true`, startup fails with a useful, value-free error if any required condition is absent:

1. `DATABASE_URL` is a valid PostgreSQL URL.
2. `GMAIL_ACCOUNTS` is non-empty and contains unique lowercase identifiers using letters, digits, and underscores.
3. Every listed ID has exactly one `<ID>_EMAIL` and `<ID>_REFRESH_TOKEN` variable.
4. Email values are syntactically valid and distinct.
5. OAuth client ID and secret are present.
6. `OPENAI_API_KEY` and `OPENAI_MODEL` are present.
7. `GMAIL_NOTIFICATION_CHAT_ID` is a valid Telegram chat ID.
8. The poll interval is a positive integer.
9. `EMAIL_SOURCE_LANGUAGE` is one of `en`, `ru`, or `es`.
10. When MCP is enabled, `GMAIL_MCP_SERVER_URL` is an HTTPS URL.

Error messages name the missing setting but never include its value. Secrets, access tokens, refresh tokens, and authorization headers never enter log messages.

## Runtime Behavior Determined by Configuration

### Delivery and access

Background polling has no originating Telegram update, so `GMAIL_NOTIFICATION_CHAT_ID` is the only destination for new-email notifications. `/language` and `/gmail` are accepted only in that same chat. The design does not add a separate chat or user allowlist.

### Initial polling

On a mailbox's first run, the bot records its current Gmail position without forwarding historical messages. Later polls process newly observed INBOX messages. PostgreSQL persists mailbox checkpoints and the unique pair `(mailbox_id, gmail_message_id)`, so restarts and retries cannot forward the same email twice.

### Translation

`EMAIL_SOURCE_LANGUAGE` is global and cannot be changed through Telegram. Each chat's target language is stored in PostgreSQL. If source and target language are equal, no OpenAI call is made. Translation failure does not block delivery of the original message.

### Gmail MCP

`GMAIL_MCP_ENABLED=false` disables `/gmail` without disabling Gmail polling or translation. When enabled, MCP receives a short-lived access token for one mailbox per request. Refresh tokens and the OAuth client secret are never sent to OpenAI.

The allowed Gmail tools are fixed in application code to `search_threads`, `get_thread`, and `get_message`; this security boundary is not configurable through `.env`.

## Mailbox Onboarding

For each new mailbox:

1. Choose a stable lowercase ID.
2. Add the ID to `FILE_UPLOADER_BOT_GMAIL_ACCOUNTS`.
3. Add `FILE_UPLOADER_BOT_GMAIL_<ID>_EMAIL`.
4. Add `FILE_UPLOADER_BOT_GMAIL_<ID>_REFRESH_TOKEN`.
5. Map those two shared variables to `GMAIL_<ID>_EMAIL` and `GMAIL_<ID>_REFRESH_TOKEN` in `web-folders/docker-compose.yaml`.
6. Recreate the bot service.

Adding a mailbox never changes OAuth client ID/secret, the notification chat, or application code.

## Test Requirements

Configuration tests must cover:

- Gmail-disabled startup with no Gmail or database variables.
- Gmail-enabled startup with valid two-mailbox configuration.
- Missing, duplicate, or malformed mailbox IDs.
- Missing per-mailbox email or refresh token.
- Invalid poll interval, chat ID, source language, and MCP URL.
- Conditional OpenAI requirements.
- Redaction of secret values from validation and logs.
- PostgreSQL checkpoint and deduplication persistence across restarts.
- First-run baseline without historical forwarding.
- Separate token refresh for `vera` and `tamara`.
- Production Compose mapping from every `FILE_UPLOADER_BOT_*` variable.

Normal automated tests use fakes and never require real OAuth or Telegram credentials.

## Rejected Alternatives

- **A single JSON mailbox variable** would make arbitrary mailbox addition easier in Compose, but it is less readable and contradicts the selected one-refresh-token-variable-per-mailbox policy.
- **Reading both prefixed and bare names inside the app** would hide deployment concerns poorly and create two runtime configuration vocabularies.
- **A SQLite sidecar file** would avoid PostgreSQL setup but would conflict with the shared infrastructure, which already provides one PostgreSQL server and per-application databases.
- **Forwarding the entire shared `.env` through `env_file`** would expose unrelated service secrets inside the bot container.

## Scope Boundary

This design fixes the environment, persistence, deployment, and validation contract. The separate Gmail feature specification remains the source of truth for MIME parsing, delivery formatting, retries, attachment handling, translation prompts, MCP behavior, and Telegram command UX.

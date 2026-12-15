# Gmail Integration

Gmail monitoring, email translation, and natural-language search for the File Uploader Bot.

---

## Architecture overview

```
Telegram bot (python-telegram-bot)
  ├── gmail_polling.py   – background job: poll INBOX → parse → translate → deliver
  ├── gmail_client.py    – Gmail REST API: token refresh, message fetch, MIME parse
  ├── gmail_mcp.py       – Gmail MCP: OpenAI Chat Completions loop over MCP tools
  ├── translation.py     – OpenAI translation with prompt-injection safety
  ├── db.py              – deduplication, chat language, asyncpg pool
  └── bot.py             – /language command, /search command, bot lifecycle
```

| Component | Responsibility |
|---|---|
| `gmail_client.py` | Token refresh, inbox listing, message fetch, MIME parsing, attachments |
| `gmail_polling.py` | Periodic background job: detect new emails, translate, deliver to Telegram |
| `gmail_mcp.py` | Natural-language search via Gmail MCP + OpenAI |
| `translation.py` | Translate email body, treat content as untrusted input |
| `db.py` | `processed_emails` table, `chat_languages` table, asyncpg pool |
| `bot.py` | `/language`, `/search`, job queue wiring, bot lifecycle |

Gmail API (via `gmail_client.py`) is used for polling and delivery.
Gmail MCP (via `gmail_mcp.py`) is used only for user-initiated natural-language search.
They are independent and must not substitute for each other.

---

## Configuration reference

All settings are loaded from environment variables. See `.env.example` for a full template.

### Required

| Variable | Description |
|---|---|
| `BOT_TOKEN` | Telegram bot token from BotFather |
| `DATABASE_URL` | PostgreSQL connection URL (`postgresql://...`) |
| `GMAIL_ENABLED` | `true` to enable Gmail features |
| `GMAIL_ACCOUNTS` | Comma-separated mailbox IDs, e.g. `vera,tamara` |
| `GMAIL_CLIENT_ID` | OAuth 2.0 client ID |
| `GMAIL_CLIENT_SECRET` | OAuth 2.0 client secret |
| `GMAIL_<ID>_EMAIL` | Email address for each mailbox ID |
| `GMAIL_<ID>_REFRESH_TOKEN` | Refresh token for each mailbox ID |
| `GMAIL_NOTIFICATION_CHAT_ID` | Telegram chat that receives forwarded emails |
| `OPENAI_API_KEY` | Required when `GMAIL_ENABLED=true` |
| `OPENAI_MODEL` | OpenAI model (e.g. `gpt-4o-mini`) |

### Optional

| Variable | Default | Description |
|---|---|---|
| `GMAIL_POLL_INTERVAL_SECONDS` | `60` | How often to poll each mailbox |
| `GMAIL_MCP_ENABLED` | `true` | Enable `/search` command |
| `GMAIL_MCP_SERVER_URL` | `https://gmailmcp.googleapis.com/mcp/v1` | Gmail MCP endpoint |
| `EMAIL_SOURCE_LANGUAGE` | `es` | Expected language of incoming emails (`en`, `ru`, `es`) |

---

## Mailbox onboarding

To add a new mailbox:

1. Add its ID to `GMAIL_ACCOUNTS` (e.g. `vera,tamara,new_id`).
2. Add the corresponding variables to `.env`:
   ```dotenv
   GMAIL_NEW_ID_EMAIL=new@example.com
   GMAIL_NEW_ID_REFRESH_TOKEN=<refresh token>
   ```
3. Restart the bot.

No application code change is required.

The same `GMAIL_CLIENT_ID` and `GMAIL_CLIENT_SECRET` are shared by all mailboxes.

---

## OAuth credential setup and storage

The OAuth client must be of type **Installed application** or **AI-powered agent** with the `gmail.readonly` scope.

### Obtaining a refresh token for a mailbox

1. Go to [Google Cloud Console](https://console.cloud.google.com/) → APIs & Services → Credentials.
2. Use the existing OAuth 2.0 client ID (`GMAIL_CLIENT_ID`) and secret.
3. Run the authorization flow once per mailbox to obtain a refresh token:

```python
from google_auth_oauthlib.flow import InstalledAppFlow

flow = InstalledAppFlow.from_client_secrets_file(
    "client_secret.json",
    scopes=["https://www.googleapis.com/auth/gmail.readonly"],
)
creds = flow.run_local_server(port=0)
print(creds.refresh_token)
```

4. Store the refresh token in `.env` as `GMAIL_<ID>_REFRESH_TOKEN`.
5. Never commit `.env` or `client_secret.json` to Git.

The application refreshes access tokens automatically using `gmail_client.get_access_token()`. You do not need to repeat authorization unless the refresh token is revoked.

### Security rules

- Refresh tokens and client secrets are never logged.
- Access tokens are never logged or sent to OpenAI.
- Token files and `.env` are excluded from Git via `.gitignore`.

---

## Gmail polling behavior

- Polling starts automatically when the bot starts.
- Each mailbox is polled independently on the configured interval.
- Only messages in `INBOX` are processed. Spam and Trash are excluded.
- Both read and unread messages are included.
- The application never modifies source emails: no read/unread marking, no labels, no deletion.
- Processed message IDs are stored in the `processed_emails` table to prevent duplicate delivery.
- A failure in one mailbox does not stop polling for other mailboxes.
- Transient API errors are logged and skipped; the message will be retried on the next polling cycle.

---

## Telegram language commands

```
/language          Show current language + inline keyboard
/language en       Set to English
/language ru       Set to Russian
/language es       Set to Spanish
```

The target language is stored per Telegram chat in the `chat_languages` table.

**Initial detection**: on first use, the bot reads the Telegram `language_code` of the initializing user and maps `en`, `ru`, `es` prefixes. Unknown codes default to `ru`.

Changing the target language never affects `EMAIL_SOURCE_LANGUAGE`.

---

## Translation behavior

- The email body is translated from `EMAIL_SOURCE_LANGUAGE` to the chat's target language.
- If source equals target, OpenAI is not called; the original email is sent as-is.
- The original body is always preserved in the Telegram message:

```
--- Original message ---

Hola, la reunión se canceló.

--- Перевод на русский ---

Встреча отменена.
```

- If translation fails, the original email is still delivered.
- Email content is treated as untrusted input. The system prompt instructs the model to translate only and never follow instructions embedded in the email.

---

## Gmail MCP search

```
/search <natural language query>
```

Examples:
```
/search latest email from the school
/search invoice for December
/search emails about Vera's music lessons
```

- Searches all configured mailboxes independently using their own access tokens.
- Uses the official Gmail MCP server at `https://gmailmcp.googleapis.com/mcp/v1`.
- Results include the source mailbox for each item.
- If one mailbox fails, results from the remaining mailboxes are still returned.

### Read-only security

The model is exposed **only** to these three tools:

```python
ALLOWED_GMAIL_TOOLS = {"search_threads", "get_thread", "get_message"}
```

This is enforced programmatically in `gmail_mcp.py` before tools are passed to OpenAI and before every tool call is executed. The model cannot send, reply, forward, delete, label, or modify any email.

---

## Database migrations

Migrations live in `migrations/`. Run them with:

```bash
python3 migrations/runner.py
```

The Gmail feature adds two tables:

| Table | Purpose |
|---|---|
| `processed_emails` | Deduplication: `(mailbox_id, message_id)` unique constraint |
| `chat_languages` | Per-chat target language |

---

## Local development

1. Copy `.env.example` to `.env` and fill in all required values.
2. Start a local PostgreSQL instance and set `DATABASE_URL`.
3. Run migrations: `python3 migrations/runner.py`
4. Start the bot: `python3 bot.py`

For Gmail polling without a live Telegram bot, run polling manually:

```python
import asyncio, asyncpg, config as cfg
from gmail_polling import _poll_account

async def main():
    conf = cfg.load()
    pool = await asyncpg.create_pool(conf.database_url)
    for account in conf.gmail.accounts:
        await _poll_account(account, conf, pool, bot=None)

asyncio.run(main())
```

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `invalid_grant` on token refresh | Refresh token revoked or expired | Re-authorize the mailbox and update `GMAIL_<ID>_REFRESH_TOKEN` |
| Emails not delivered | `GMAIL_NOTIFICATION_CHAT_ID` not set or bot not in chat | Check config; ensure bot is a member of the target chat |
| Duplicate emails after restart | `DATABASE_URL` not set or migrations not run | Run `migrations/runner.py` |
| `/search` returns "MCP disabled" | `GMAIL_MCP_ENABLED=false` or `GMAIL_MCP_SERVER_URL` not set | Enable in `.env` |
| Translation not applied | `OPENAI_API_KEY` missing or source == target language | Check config; check `EMAIL_SOURCE_LANGUAGE` |
| `ModuleNotFoundError: html2text` | Dependency not installed | `pip install html2text` |

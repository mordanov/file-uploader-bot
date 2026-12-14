# Gmail Environment Configuration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement the approved Gmail configuration contract in `file-uploader-bot` and wire it to a dedicated database in the existing shared PostgreSQL deployment.

**Architecture:** A typed `config.py` boundary validates bare runtime variables and exposes nested Gmail account configuration. The existing bot consumes that boundary, while `web-folders` remains responsible for prefixing deployment values, provisioning one PostgreSQL database, and forwarding explicit mailbox variables.

**Tech Stack:** Python 3.12, dataclasses, `python-dotenv`, pytest, Docker Compose, and the shared PostgreSQL 18 infrastructure.

---

## File Structure

- Create `file-uploader-bot/config.py` for typed configuration and validation.
- Create `file-uploader-bot/tests/unit/test_config.py` for configuration contract tests.
- Modify `file-uploader-bot/bot.py` to consume one validated configuration object.
- Modify `file-uploader-bot/.env.example` to document every local/runtime parameter with placeholders.
- Modify `web-folders/sites.yaml` to register the bot's shared-PostgreSQL database.
- Modify `web-folders/docker-compose.yaml` to provision DB credentials, map prefixed variables, and declare database dependencies.
- Modify `web-folders/.env.example` to document the deployment variables.
- Modify `web-folders/tests/postgres-migration/test_compose_topology.py` to verify the service uses only the shared PostgreSQL database.

## Scope

This plan implements configuration, startup validation, `.env` documentation, and database deployment wiring. Gmail polling, MIME processing, translation, Telegram commands, and MCP calls remain in the implementation plan derived from `docs/gmail_check_search_feature.md`.

---

### Task 1: Define the Configuration Contract

**Files:**
- Create: `config.py`

- [ ] **Step 1: Add the public types without parser behavior**

```python
from dataclasses import dataclass, field
from typing import Mapping


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class GmailAccountConfig:
    mailbox_id: str
    email: str
    refresh_token: str = field(repr=False)


@dataclass(frozen=True)
class GmailConfig:
    accounts: tuple[GmailAccountConfig, ...]
    client_id: str
    client_secret: str = field(repr=False)
    poll_interval_seconds: int
    notification_chat_id: int
    mcp_enabled: bool
    mcp_server_url: str
    source_language: str


@dataclass(frozen=True)
class AppConfig:
    bot_token: str = field(repr=False)
    archive_url: str
    archive_folder_id: str
    archive_api_key: str = field(repr=False)
    openai_api_key: str = field(repr=False)
    openai_model: str
    tg_local_server: str
    database_url: str = field(repr=False)
    gmail: GmailConfig | None


def load_config(environ: Mapping[str, str] | None = None) -> AppConfig:
    raise NotImplementedError
```

- [ ] **Step 2: Verify the contract compiles**

Run: `python3 -m py_compile config.py`

Expected: command exits with status 0.

- [ ] **Step 3: Commit the contract**

```bash
git add config.py
git commit -m "refactor: define bot configuration contract"
```

### Task 2: Write Failing Configuration Boundary Tests

**Files:**
- Create: `tests/unit/test_config.py`

- [ ] **Step 1: Add the complete boundary test file**

```python
import pytest

from config import ConfigError, load_config


BASE_ENV = {
    "BOT_TOKEN": "test-bot-token",
    "ARCHIVE_URL": "https://archive.example/upload",
    "ARCHIVE_FOLDER_ID": "5",
}


def gmail_env(**overrides: str) -> dict[str, str]:
    values = {
        **BASE_ENV,
        "OPENAI_API_KEY": "test-openai-key",
        "OPENAI_MODEL": "test-model",
        "DATABASE_URL": (
            "postgresql+asyncpg://file_uploader_bot_user:password"
            "@localhost:5432/file_uploader_bot"
        ),
        "GMAIL_ENABLED": "true",
        "GMAIL_ACCOUNTS": "vera,tamara",
        "GMAIL_CLIENT_ID": "test-client-id",
        "GMAIL_CLIENT_SECRET": "test-client-secret",
        "GMAIL_VERA_EMAIL": "vera@example.test",
        "GMAIL_VERA_REFRESH_TOKEN": "vera-refresh-secret",
        "GMAIL_TAMARA_EMAIL": "tamara@example.test",
        "GMAIL_TAMARA_REFRESH_TOKEN": "tamara-refresh-secret",
        "GMAIL_POLL_INTERVAL_SECONDS": "60",
        "GMAIL_NOTIFICATION_CHAT_ID": "-1001234567890",
        "GMAIL_MCP_ENABLED": "true",
        "GMAIL_MCP_SERVER_URL": "https://gmailmcp.googleapis.com/mcp/v1",
        "EMAIL_SOURCE_LANGUAGE": "es",
    }
    values.update(overrides)
    return values


def test_disabled_gmail_preserves_existing_minimal_configuration():
    config = load_config(BASE_ENV)

    assert config.bot_token == "test-bot-token"
    assert config.archive_url == "https://archive.example/upload"
    assert config.gmail is None
    assert config.database_url == ""


def test_loads_two_independent_gmail_accounts():
    config = load_config(gmail_env())

    assert config.gmail is not None
    assert [account.mailbox_id for account in config.gmail.accounts] == [
        "vera",
        "tamara",
    ]
    assert [account.email for account in config.gmail.accounts] == [
        "vera@example.test",
        "tamara@example.test",
    ]
    assert config.gmail.poll_interval_seconds == 60
    assert config.gmail.notification_chat_id == -1001234567890
    rendered = repr(config)
    assert "test-client-secret" not in rendered
    assert "vera-refresh-secret" not in rendered
    assert "tamara-refresh-secret" not in rendered
    assert "test-bot-token" not in rendered
    assert "password@localhost" not in rendered


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("GMAIL_ACCOUNTS", "vera,vera"),
        ("GMAIL_ACCOUNTS", "Vera"),
        ("GMAIL_ACCOUNTS", "vera,tamara-two"),
        ("GMAIL_ENABLED", "sometimes"),
        ("GMAIL_POLL_INTERVAL_SECONDS", "0"),
        ("GMAIL_NOTIFICATION_CHAT_ID", "not-a-chat-id"),
        ("EMAIL_SOURCE_LANGUAGE", "de"),
        ("GMAIL_MCP_ENABLED", "sometimes"),
        ("GMAIL_MCP_SERVER_URL", "http://gmailmcp.googleapis.com/mcp/v1"),
        ("GMAIL_MCP_SERVER_URL", "https:///mcp/v1"),
        ("DATABASE_URL", "sqlite:///tmp/bot.db"),
        ("DATABASE_URL", "postgresql+asyncpg:///file_uploader_bot"),
    ],
)
def test_rejects_invalid_gmail_configuration(name: str, value: str):
    with pytest.raises(ConfigError, match=name):
        load_config(gmail_env(**{name: value}))


@pytest.mark.parametrize(
    "missing",
    [
        "DATABASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
        "GMAIL_CLIENT_ID",
        "GMAIL_CLIENT_SECRET",
        "GMAIL_VERA_EMAIL",
        "GMAIL_VERA_REFRESH_TOKEN",
        "GMAIL_TAMARA_EMAIL",
        "GMAIL_TAMARA_REFRESH_TOKEN",
        "GMAIL_NOTIFICATION_CHAT_ID",
    ],
)
def test_reports_missing_gmail_setting_without_exposing_secrets(missing: str):
    values = gmail_env()
    values.pop(missing)

    with pytest.raises(ConfigError) as exc_info:
        load_config(values)

    message = str(exc_info.value)
    assert missing in message
    assert "test-client-secret" not in message
    assert "vera-refresh-secret" not in message
    assert "tamara-refresh-secret" not in message


def test_mcp_url_is_not_required_when_mcp_is_disabled():
    values = gmail_env(GMAIL_MCP_ENABLED="false")
    values.pop("GMAIL_MCP_SERVER_URL")

    config = load_config(values)

    assert config.gmail is not None
    assert config.gmail.mcp_enabled is False
    assert config.gmail.mcp_server_url == ""


def test_rejects_duplicate_mailbox_email_addresses():
    with pytest.raises(ConfigError, match="must be unique"):
        load_config(gmail_env(GMAIL_TAMARA_EMAIL="vera@example.test"))
```

- [ ] **Step 2: Run the boundary tests and confirm the contract is not implemented**

Run: `pytest -q tests/unit/test_config.py`

Expected: all tests fail from `NotImplementedError`.

- [ ] **Step 3: Commit the failing boundary tests**

```bash
git add tests/unit/test_config.py
git commit -m "test: define Gmail configuration behavior"
```

### Task 3: Implement Configuration Parsing and Validation

**Files:**
- Modify: `config.py`

- [ ] **Step 1: Replace the stub with value-free validation**

```python
import os
import re
from dataclasses import dataclass, field
from typing import Mapping
from urllib.parse import urlparse


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class GmailAccountConfig:
    mailbox_id: str
    email: str
    refresh_token: str = field(repr=False)


@dataclass(frozen=True)
class GmailConfig:
    accounts: tuple[GmailAccountConfig, ...]
    client_id: str
    client_secret: str = field(repr=False)
    poll_interval_seconds: int
    notification_chat_id: int
    mcp_enabled: bool
    mcp_server_url: str
    source_language: str


@dataclass(frozen=True)
class AppConfig:
    bot_token: str = field(repr=False)
    archive_url: str
    archive_folder_id: str
    archive_api_key: str = field(repr=False)
    openai_api_key: str = field(repr=False)
    openai_model: str
    tg_local_server: str
    database_url: str = field(repr=False)
    gmail: GmailConfig | None


TRUE_VALUES = {"1", "true", "yes", "on"}
FALSE_VALUES = {"0", "false", "no", "off"}
MAILBOX_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _source(environ: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if environ is None else environ


def _required(values: Mapping[str, str], name: str) -> str:
    value = values.get(name, "").strip()
    if not value:
        raise ConfigError(f"{name} is required")
    return value


def _boolean(values: Mapping[str, str], name: str, default: bool) -> bool:
    raw = values.get(name)
    if raw is None or not raw.strip():
        return default
    normalized = raw.strip().lower()
    if normalized in TRUE_VALUES:
        return True
    if normalized in FALSE_VALUES:
        return False
    raise ConfigError(f"{name} must be true or false")


def _positive_integer(values: Mapping[str, str], name: str, default: int) -> int:
    raw = values.get(name, str(default)).strip()
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a positive integer") from exc
    if value <= 0:
        raise ConfigError(f"{name} must be a positive integer")
    return value


def _chat_id(values: Mapping[str, str]) -> int:
    name = "GMAIL_NOTIFICATION_CHAT_ID"
    raw = _required(values, name)
    try:
        chat_id = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer") from exc
    if chat_id == 0:
        raise ConfigError(f"{name} must be a non-zero integer")
    return chat_id


def _account_ids(values: Mapping[str, str]) -> tuple[str, ...]:
    raw = _required(values, "GMAIL_ACCOUNTS")
    mailbox_ids = tuple(part.strip() for part in raw.split(",") if part.strip())
    if not mailbox_ids:
        raise ConfigError("GMAIL_ACCOUNTS is required")
    if len(set(mailbox_ids)) != len(mailbox_ids):
        raise ConfigError("GMAIL_ACCOUNTS contains duplicate mailbox IDs")
    invalid = [item for item in mailbox_ids if not MAILBOX_ID_PATTERN.fullmatch(item)]
    if invalid:
        raise ConfigError("GMAIL_ACCOUNTS contains an invalid mailbox ID")
    return mailbox_ids


def _gmail_config(values: Mapping[str, str]) -> GmailConfig:
    database_url = _required(values, "DATABASE_URL")
    database_parts = urlparse(database_url)
    if (
        database_parts.scheme not in {"postgresql", "postgresql+asyncpg"}
        or not database_parts.hostname
        or not database_parts.path.strip("/")
    ):
        raise ConfigError(
            "DATABASE_URL must be a complete postgresql or postgresql+asyncpg URL"
        )

    _required(values, "OPENAI_API_KEY")
    _required(values, "OPENAI_MODEL")
    client_id = _required(values, "GMAIL_CLIENT_ID")
    client_secret = _required(values, "GMAIL_CLIENT_SECRET")

    accounts = []
    for mailbox_id in _account_ids(values):
        prefix = f"GMAIL_{mailbox_id.upper()}"
        email_name = f"{prefix}_EMAIL"
        token_name = f"{prefix}_REFRESH_TOKEN"
        email = _required(values, email_name)
        if not EMAIL_PATTERN.fullmatch(email):
            raise ConfigError(f"{email_name} must be a valid email address")
        accounts.append(
            GmailAccountConfig(
                mailbox_id=mailbox_id,
                email=email,
                refresh_token=_required(values, token_name),
            )
        )

    emails = [account.email.casefold() for account in accounts]
    if len(set(emails)) != len(emails):
        raise ConfigError("configured Gmail account email addresses must be unique")

    mcp_enabled = _boolean(values, "GMAIL_MCP_ENABLED", True)
    mcp_server_url = ""
    if mcp_enabled:
        mcp_server_url = values.get(
            "GMAIL_MCP_SERVER_URL",
            "https://gmailmcp.googleapis.com/mcp/v1",
        ).strip()
        mcp_parts = urlparse(mcp_server_url)
        if mcp_parts.scheme != "https" or not mcp_parts.hostname:
            raise ConfigError("GMAIL_MCP_SERVER_URL must be a complete https URL")

    source_language = values.get("EMAIL_SOURCE_LANGUAGE", "es").strip().lower()
    if source_language not in {"en", "ru", "es"}:
        raise ConfigError("EMAIL_SOURCE_LANGUAGE must be one of en, ru, es")

    return GmailConfig(
        accounts=tuple(accounts),
        client_id=client_id,
        client_secret=client_secret,
        poll_interval_seconds=_positive_integer(
            values,
            "GMAIL_POLL_INTERVAL_SECONDS",
            60,
        ),
        notification_chat_id=_chat_id(values),
        mcp_enabled=mcp_enabled,
        mcp_server_url=mcp_server_url,
        source_language=source_language,
    )


def load_config(environ: Mapping[str, str] | None = None) -> AppConfig:
    values = _source(environ)
    gmail_enabled = _boolean(values, "GMAIL_ENABLED", False)
    gmail = _gmail_config(values) if gmail_enabled else None
    return AppConfig(
        bot_token=_required(values, "BOT_TOKEN"),
        archive_url=_required(values, "ARCHIVE_URL"),
        archive_folder_id=_required(values, "ARCHIVE_FOLDER_ID"),
        archive_api_key=values.get("ARCHIVE_API_KEY", "").strip(),
        openai_api_key=values.get("OPENAI_API_KEY", "").strip(),
        openai_model=values.get("OPENAI_MODEL", "").strip(),
        tg_local_server=values.get("TG_LOCAL_SERVER", "").strip(),
        database_url=values.get("DATABASE_URL", "").strip(),
        gmail=gmail,
    )
```

- [ ] **Step 2: Run the configuration tests**

Run: `pytest -q tests/unit/test_config.py`

Expected: all tests pass.

- [ ] **Step 3: Check Python syntax**

Run: `python3 -m py_compile config.py`

Expected: command exits with status 0.

- [ ] **Step 4: Commit the parser**

```bash
git add config.py
git commit -m "feat: validate bot environment configuration"
```

### Task 4: Integrate the Bot with Validated Configuration

**Files:**
- Modify: `bot.py`
- Test: existing `tests/unit` and `tests/integration`

- [ ] **Step 1: Replace direct environment reads at the top of `bot.py`**

Keep the existing `BOT_TOKEN`, `ARCHIVE_URL`, `ARCHIVE_FOLDER_ID`, `ARCHIVE_API_KEY`, `OPENAI_API_KEY`, and `TG_LOCAL_SERVER` names because the rest of the module already uses them. Load them once from the validated object:

```python
from config import load_config


load_dotenv()

CONFIG = load_config()
BOT_TOKEN = CONFIG.bot_token
ARCHIVE_URL = CONFIG.archive_url
ARCHIVE_FOLDER_ID = CONFIG.archive_folder_id
ARCHIVE_API_KEY = CONFIG.archive_api_key
OPENAI_API_KEY = CONFIG.openai_api_key
TG_LOCAL_SERVER = CONFIG.tg_local_server
```

- [ ] **Step 2: Remove the superseded direct environment reads**

Delete the six `os.environ[...]` and `os.environ.get(...)` assignments immediately below the old `load_dotenv()` call, then remove the now-unused `import os`.

- [ ] **Step 3: Run the existing unit and integration suites**

Run: `pytest -q tests/unit tests/integration`

Expected: all current tests pass; their `tests/conftest.py` values remain sufficient because Gmail is disabled by default.

- [ ] **Step 4: Verify importing the real bot still reports missing required legacy settings clearly**

Run:

```bash
env -u BOT_TOKEN -u ARCHIVE_URL -u ARCHIVE_FOLDER_ID \
  python3 -c 'import bot'
```

Expected: exit is non-zero and the final exception says `BOT_TOKEN is required` without printing a secret.

- [ ] **Step 5: Commit the bot integration**

```bash
git add bot.py
git commit -m "refactor: use validated bot configuration"
```

### Task 5: Document the Complete Runtime `.env`

**Files:**
- Modify: `.env.example`

- [ ] **Step 1: Expand `.env.example` with placeholders and defaults only**

```dotenv
# Existing Telegram upload configuration
BOT_TOKEN=
ARCHIVE_URL=
ARCHIVE_FOLDER_ID=
ARCHIVE_API_KEY=
TG_LOCAL_SERVER=

# Existing OpenAI features. Required when GMAIL_ENABLED=true.
OPENAI_API_KEY=
OPENAI_MODEL=

# Required by backfill.py only
TELEGRAM_API_ID=
TELEGRAM_API_HASH=
TELEGRAM_SESSION=backfill_session

# Required when GMAIL_ENABLED=true. Use a PostgreSQL database.
DATABASE_URL=

# Gmail feature switch and OAuth client
GMAIL_ENABLED=false
GMAIL_ACCOUNTS=vera,tamara
GMAIL_CLIENT_ID=
GMAIL_CLIENT_SECRET=

# One email + refresh-token pair per ID listed in GMAIL_ACCOUNTS
GMAIL_VERA_EMAIL=
GMAIL_VERA_REFRESH_TOKEN=
GMAIL_TAMARA_EMAIL=
GMAIL_TAMARA_REFRESH_TOKEN=

# Gmail delivery and polling
GMAIL_POLL_INTERVAL_SECONDS=60
GMAIL_NOTIFICATION_CHAT_ID=

# Official Gmail MCP
GMAIL_MCP_ENABLED=true
GMAIL_MCP_SERVER_URL=https://gmailmcp.googleapis.com/mcp/v1

# Global expected email source language: en, ru, or es
EMAIL_SOURCE_LANGUAGE=es
```

- [ ] **Step 2: Verify no example value resembles a real secret**

Run:

```bash
grep -En '1097271825985|mordanova\\.|=[A-Za-z0-9_-]{30,}' .env.example
```

Expected: no output and exit status 1 because no matching secret-like value exists.

- [ ] **Step 3: Commit the environment reference**

```bash
git add .env.example
git commit -m "docs: document Gmail runtime environment"
```

### Task 6: Add Shared-Deployment Topology Tests

**Files:**
- Modify: `../web-folders/tests/postgres-migration/test_compose_topology.py`

- [ ] **Step 1: Add a failing database topology test**

Add this test after `test_application_dependencies_and_storage_use_only_shared_database`:

```python
def test_file_uploader_bot_uses_dedicated_shared_database():
    config = render_compose()
    services = config["services"]
    uploader = services["file-uploader-bot"]

    assert uploader["environment"]["DATABASE_URL"].startswith(
        "postgresql+asyncpg://file_uploader_bot_user:"
    )
    assert "@recipes-db:5432/file_uploader_bot" in uploader["environment"][
        "DATABASE_URL"
    ]
    assert "recipes-db" in uploader["depends_on"]
    assert "db-password-sync" in uploader["depends_on"]

    postgres_env = services["recipes-db"]["environment"]
    sync_env = services["db-password-sync"]["environment"]
    for name in (
        "FILE_UPLOADER_BOT_POSTGRES_DB",
        "FILE_UPLOADER_BOT_POSTGRES_USER",
        "FILE_UPLOADER_BOT_POSTGRES_PASSWORD",
    ):
        assert name in postgres_env
        assert name in sync_env
```

- [ ] **Step 2: Add a failing environment mapping test**

Add:

```python
def test_file_uploader_bot_maps_all_gmail_environment_variables():
    uploader = render_compose()["services"]["file-uploader-bot"]["environment"]

    runtime_names = {
        "GMAIL_ENABLED",
        "GMAIL_ACCOUNTS",
        "GMAIL_CLIENT_ID",
        "GMAIL_CLIENT_SECRET",
        "GMAIL_VERA_EMAIL",
        "GMAIL_VERA_REFRESH_TOKEN",
        "GMAIL_TAMARA_EMAIL",
        "GMAIL_TAMARA_REFRESH_TOKEN",
        "GMAIL_POLL_INTERVAL_SECONDS",
        "GMAIL_NOTIFICATION_CHAT_ID",
        "GMAIL_MCP_ENABLED",
        "GMAIL_MCP_SERVER_URL",
        "EMAIL_SOURCE_LANGUAGE",
        "OPENAI_MODEL",
    }
    assert runtime_names <= uploader.keys()
```

- [ ] **Step 3: Run the focused shared-infrastructure tests**

Run from `../web-folders`:

```bash
pytest -q tests/postgres-migration/test_compose_topology.py \
  -k 'file_uploader_bot'
```

Expected: both tests fail because the service has no database URL or Gmail mappings.

- [ ] **Step 4: Commit the failing topology tests**

From `../web-folders`:

```bash
git add tests/postgres-migration/test_compose_topology.py
git commit -m "test: require uploader Gmail deployment wiring"
```

### Task 7: Wire the Shared PostgreSQL Database

**Files:**
- Modify: `../web-folders/sites.yaml`
- Modify: `../web-folders/docker-compose.yaml`

- [ ] **Step 1: Add the database declaration to the file-uploader site**

Replace the existing site entry with:

```yaml
  - id: file-uploader-bot
    db:
      db_var: FILE_UPLOADER_BOT_POSTGRES_DB
      user_var: FILE_UPLOADER_BOT_POSTGRES_USER
      password_var: FILE_UPLOADER_BOT_POSTGRES_PASSWORD
    compose_services: [file-uploader-bot]
```

- [ ] **Step 2: Add database values to `recipes-db` and `db-password-sync`**

In each service's environment block, immediately before `volumes:`, add:

```yaml
      FILE_UPLOADER_BOT_POSTGRES_DB: ${FILE_UPLOADER_BOT_POSTGRES_DB:-file_uploader_bot}
      FILE_UPLOADER_BOT_POSTGRES_USER: ${FILE_UPLOADER_BOT_POSTGRES_USER:-file_uploader_bot_user}
      FILE_UPLOADER_BOT_POSTGRES_PASSWORD: ${FILE_UPLOADER_BOT_POSTGRES_PASSWORD:-change-me-file-uploader-bot-db}
```

- [ ] **Step 3: Update the file-uploader service environment and dependencies**

Replace the service with this equivalent:

```yaml
  file-uploader-bot:
    image: ghcr.io/mordanov/file-uploader-bot:latest
    restart: unless-stopped
    depends_on:
      telegram-bot-api:
        condition: service_started
      recipes-db:
        condition: service_healthy
      db-password-sync:
        condition: service_completed_successfully
    environment:
      BOT_TOKEN: ${FILE_UPLOADER_BOT_BOT_TOKEN:?FILE_UPLOADER_BOT_BOT_TOKEN is required}
      ARCHIVE_URL: ${FILE_UPLOADER_BOT_ARCHIVE_URL:-http://archive-backend:8000/api/v1/uploads/sortout}
      ARCHIVE_FOLDER_ID: ${FILE_UPLOADER_BOT_ARCHIVE_FOLDER_ID:?FILE_UPLOADER_BOT_ARCHIVE_FOLDER_ID is required}
      ARCHIVE_API_KEY: ${ARCHIVE_SORTOUT_API_KEY:-}
      OPENAI_API_KEY: ${FILE_UPLOADER_BOT_OPENAI_API_KEY:-}
      OPENAI_MODEL: ${FILE_UPLOADER_BOT_OPENAI_MODEL:-}
      TG_LOCAL_SERVER: http://telegram-bot-api:8081
      DATABASE_URL: postgresql+asyncpg://${FILE_UPLOADER_BOT_POSTGRES_USER:-file_uploader_bot_user}:${FILE_UPLOADER_BOT_POSTGRES_PASSWORD:-change-me-file-uploader-bot-db}@recipes-db:5432/${FILE_UPLOADER_BOT_POSTGRES_DB:-file_uploader_bot}
      GMAIL_ENABLED: ${FILE_UPLOADER_BOT_GMAIL_ENABLED:-false}
      GMAIL_ACCOUNTS: ${FILE_UPLOADER_BOT_GMAIL_ACCOUNTS:-vera,tamara}
      GMAIL_CLIENT_ID: ${FILE_UPLOADER_BOT_GMAIL_CLIENT_ID:-}
      GMAIL_CLIENT_SECRET: ${FILE_UPLOADER_BOT_GMAIL_CLIENT_SECRET:-}
      GMAIL_VERA_EMAIL: ${FILE_UPLOADER_BOT_GMAIL_VERA_EMAIL:-}
      GMAIL_VERA_REFRESH_TOKEN: ${FILE_UPLOADER_BOT_GMAIL_VERA_REFRESH_TOKEN:-}
      GMAIL_TAMARA_EMAIL: ${FILE_UPLOADER_BOT_GMAIL_TAMARA_EMAIL:-}
      GMAIL_TAMARA_REFRESH_TOKEN: ${FILE_UPLOADER_BOT_GMAIL_TAMARA_REFRESH_TOKEN:-}
      GMAIL_POLL_INTERVAL_SECONDS: ${FILE_UPLOADER_BOT_GMAIL_POLL_INTERVAL_SECONDS:-60}
      GMAIL_NOTIFICATION_CHAT_ID: ${FILE_UPLOADER_BOT_GMAIL_NOTIFICATION_CHAT_ID:-}
      GMAIL_MCP_ENABLED: ${FILE_UPLOADER_BOT_GMAIL_MCP_ENABLED:-true}
      GMAIL_MCP_SERVER_URL: ${FILE_UPLOADER_BOT_GMAIL_MCP_SERVER_URL:-https://gmailmcp.googleapis.com/mcp/v1}
      EMAIL_SOURCE_LANGUAGE: ${FILE_UPLOADER_BOT_EMAIL_SOURCE_LANGUAGE:-es}
```

- [ ] **Step 4: Run the focused topology tests**

Run:

```bash
pytest -q tests/postgres-migration/test_compose_topology.py \
  -k 'file_uploader_bot'
```

Expected: both uploader topology tests pass.

- [ ] **Step 5: Render the complete Compose model**

Run: `docker compose config --quiet`

Expected: exit status 0.

- [ ] **Step 6: Commit the shared topology**

```bash
git add sites.yaml docker-compose.yaml
git commit -m "feat: wire uploader to shared postgres"
```

### Task 8: Document the Shared Deployment `.env`

**Files:**
- Modify: `../web-folders/.env.example`

- [ ] **Step 1: Replace the file-uploader section with the complete variable set**

```dotenv
# --- file-uploader-bot (Telegram -> family-archive uploader + Gmail) ---
FILE_UPLOADER_BOT_BOT_TOKEN=
FILE_UPLOADER_BOT_ARCHIVE_FOLDER_ID=
FILE_UPLOADER_BOT_ARCHIVE_URL=http://archive-backend:8000/api/v1/uploads/sortout
FILE_UPLOADER_BOT_OPENAI_API_KEY=
FILE_UPLOADER_BOT_OPENAI_MODEL=
FILE_UPLOADER_BOT_TELEGRAM_API_ID=
FILE_UPLOADER_BOT_TELEGRAM_API_HASH=

FILE_UPLOADER_BOT_POSTGRES_DB=file_uploader_bot
FILE_UPLOADER_BOT_POSTGRES_USER=file_uploader_bot_user
FILE_UPLOADER_BOT_POSTGRES_PASSWORD=

FILE_UPLOADER_BOT_GMAIL_ENABLED=false
FILE_UPLOADER_BOT_GMAIL_ACCOUNTS=vera,tamara
FILE_UPLOADER_BOT_GMAIL_CLIENT_ID=
FILE_UPLOADER_BOT_GMAIL_CLIENT_SECRET=
FILE_UPLOADER_BOT_GMAIL_VERA_EMAIL=
FILE_UPLOADER_BOT_GMAIL_VERA_REFRESH_TOKEN=
FILE_UPLOADER_BOT_GMAIL_TAMARA_EMAIL=
FILE_UPLOADER_BOT_GMAIL_TAMARA_REFRESH_TOKEN=
FILE_UPLOADER_BOT_GMAIL_POLL_INTERVAL_SECONDS=60
FILE_UPLOADER_BOT_GMAIL_NOTIFICATION_CHAT_ID=
FILE_UPLOADER_BOT_GMAIL_MCP_ENABLED=true
FILE_UPLOADER_BOT_GMAIL_MCP_SERVER_URL=https://gmailmcp.googleapis.com/mcp/v1
FILE_UPLOADER_BOT_EMAIL_SOURCE_LANGUAGE=es
```

Keep the existing comment explaining that archive API authorization comes from `ARCHIVE_SORTOUT_API_KEY`.
Do not add `FILE_UPLOADER_BOT_DATABASE_URL`; Compose constructs the runtime value from the three PostgreSQL variables.

- [ ] **Step 2: Validate example completeness**

Run:

```bash
python3 - <<'PY'
from pathlib import Path

expected = {
    "FILE_UPLOADER_BOT_GMAIL_ENABLED",
    "FILE_UPLOADER_BOT_GMAIL_ACCOUNTS",
    "FILE_UPLOADER_BOT_GMAIL_CLIENT_ID",
    "FILE_UPLOADER_BOT_GMAIL_CLIENT_SECRET",
    "FILE_UPLOADER_BOT_GMAIL_VERA_EMAIL",
    "FILE_UPLOADER_BOT_GMAIL_VERA_REFRESH_TOKEN",
    "FILE_UPLOADER_BOT_GMAIL_TAMARA_EMAIL",
    "FILE_UPLOADER_BOT_GMAIL_TAMARA_REFRESH_TOKEN",
    "FILE_UPLOADER_BOT_GMAIL_POLL_INTERVAL_SECONDS",
    "FILE_UPLOADER_BOT_GMAIL_NOTIFICATION_CHAT_ID",
    "FILE_UPLOADER_BOT_GMAIL_MCP_ENABLED",
    "FILE_UPLOADER_BOT_GMAIL_MCP_SERVER_URL",
    "FILE_UPLOADER_BOT_EMAIL_SOURCE_LANGUAGE",
    "FILE_UPLOADER_BOT_OPENAI_MODEL",
    "FILE_UPLOADER_BOT_POSTGRES_DB",
    "FILE_UPLOADER_BOT_POSTGRES_USER",
    "FILE_UPLOADER_BOT_POSTGRES_PASSWORD",
}
text = Path(".env.example").read_text()
missing = sorted(name for name in expected if f"{name}=" not in text)
assert not missing, missing
print("all Gmail/PostgreSQL deployment variables documented")
PY
```

Expected: prints `all Gmail/PostgreSQL deployment variables documented`.

- [ ] **Step 3: Commit the deployment reference**

```bash
git add .env.example
git commit -m "docs: document uploader Gmail deployment env"
```

### Task 9: Run Full Verification in Both Repositories

**Files:**
- None

- [ ] **Step 1: Run the bot test suites**

Run from `file-uploader-bot`:

```bash
pytest -q tests/unit tests/integration
```

Expected: all tests pass.

- [ ] **Step 2: Run the shared-infrastructure tests**

Run from `../web-folders`:

```bash
pytest -q tests/postgres-migration/test_compose_topology.py
```

Expected: all topology tests pass.

- [ ] **Step 3: Check Compose and both repository diffs**

Run:

```bash
(cd ../web-folders && docker compose config --quiet)
git diff --check
(cd ../web-folders && git diff --check)
```

Expected: every command exits with status 0.

- [ ] **Step 4: Confirm both worktrees contain only intentional committed changes**

Run:

```bash
git status --short --branch
(cd ../web-folders && git status --short --branch)
```

Expected: the two implementation branches are ahead of their remotes only for the task commits. The pre-existing untracked `docs/gmail_check_search_feature.md` and `.DS_Store` remain untouched in `file-uploader-bot`.

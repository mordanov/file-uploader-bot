import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from config import ConfigError, load_config


BASE_ENV = {
    "BOT_TOKEN": "test-bot-token",
    "ARCHIVE_URL": "https://archive.example/upload",
    "ARCHIVE_FOLDER_ID": "5",
    "ARCHIVE_API_KEY": "test-archive-key",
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
        "GMAIL_ACCOUNTS": "vera,taisia",
        "GMAIL_CLIENT_ID": "test-client-id",
        "GMAIL_CLIENT_SECRET": "test-client-secret",
        "GMAIL_VERA_EMAIL": "vera@example.test",
        "GMAIL_VERA_REFRESH_TOKEN": "vera-refresh-secret",
        "GMAIL_TAISIA_EMAIL": "taisia@example.test",
        "GMAIL_TAISIA_REFRESH_TOKEN": "taisia-refresh-secret",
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
        "taisia",
    ]
    assert [account.email for account in config.gmail.accounts] == [
        "vera@example.test",
        "taisia@example.test",
    ]
    assert [account.refresh_token for account in config.gmail.accounts] == [
        "vera-refresh-secret",
        "taisia-refresh-secret",
    ]
    assert config.gmail.poll_interval_seconds == 60
    assert config.gmail.notification_chat_id == -1001234567890


def test_repr_does_not_expose_secrets():
    rendered = repr(load_config(gmail_env()))

    assert "test-bot-token" not in rendered
    assert "test-archive-key" not in rendered
    assert "test-openai-key" not in rendered
    assert "test-client-secret" not in rendered
    assert "vera-refresh-secret" not in rendered
    assert "taisia-refresh-secret" not in rendered
    assert "password@localhost" not in rendered


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("GMAIL_ACCOUNTS", "vera,vera"),
        ("GMAIL_ACCOUNTS", "Vera"),
        ("GMAIL_ACCOUNTS", "vera,taisia-two"),
        ("GMAIL_VERA_EMAIL", "vera.example.test"),
        ("GMAIL_TAISIA_EMAIL", "taisia@example"),
        ("GMAIL_ENABLED", "sometimes"),
        ("GMAIL_POLL_INTERVAL_SECONDS", "0"),
        ("GMAIL_NOTIFICATION_CHAT_ID", "not-a-chat-id"),
        ("EMAIL_SOURCE_LANGUAGE", "de"),
        ("GMAIL_MCP_ENABLED", "sometimes"),
        ("GMAIL_MCP_SERVER_URL", "http://gmailmcp.googleapis.com/mcp/v1"),
        ("GMAIL_MCP_SERVER_URL", "https:///mcp/v1"),
        ("GMAIL_MCP_SERVER_URL", "https://token@example.test/mcp"),
        ("GMAIL_MCP_SERVER_URL", "https://user:secret@example.test/mcp"),
        ("GMAIL_MCP_SERVER_URL", "https://example.test/mcp?token=x"),
        ("GMAIL_MCP_SERVER_URL", "https://example.test/mcp#token=x"),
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
        "GMAIL_TAISIA_EMAIL",
        "GMAIL_TAISIA_REFRESH_TOKEN",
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
    assert "test-bot-token" not in message
    assert "test-openai-key" not in message
    assert "test-client-secret" not in message
    assert "vera-refresh-secret" not in message
    assert "taisia-refresh-secret" not in message
    assert "password@localhost" not in message


def test_mcp_url_is_not_required_when_mcp_is_disabled():
    values = gmail_env(GMAIL_MCP_ENABLED="false")
    values.pop("GMAIL_MCP_SERVER_URL")

    config = load_config(values)

    assert config.gmail is not None
    assert config.gmail.mcp_enabled is False
    assert config.gmail.mcp_server_url == ""


def test_rejects_duplicate_mailbox_email_addresses():
    with pytest.raises(ConfigError, match="must be unique"):
        load_config(gmail_env(GMAIL_TAISIA_EMAIL="vera@example.test"))

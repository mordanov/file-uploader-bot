import os
import re
from dataclasses import dataclass, field
from typing import Mapping
from urllib.parse import urlsplit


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


_MAILBOX_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
_EMAIL_LOCAL_PATTERN = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+$")
_HOST_LABEL_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?$")
_INTEGER_PATTERN = re.compile(r"^[+-]?[0-9]+$")
_DEFAULT_MCP_SERVER_URL = "https://gmailmcp.googleapis.com/mcp/v1"


def _value(values: Mapping[str, str], name: str, default: str = "") -> str:
    raw = values.get(name, default)
    return raw.strip() if isinstance(raw, str) else ""


def _required(values: Mapping[str, str], name: str) -> str:
    value = _value(values, name)
    if not value:
        raise ConfigError(f"{name} is required")
    return value


def _boolean(values: Mapping[str, str], name: str, default: bool) -> bool:
    if name not in values:
        return default

    raw = _value(values, name)
    if raw.lower() in {"1", "true", "yes", "on"}:
        return True
    if raw.lower() in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"{name} must be a boolean")


def _integer(values: Mapping[str, str], name: str, default: int | None = None) -> int:
    raw = (
        _value(values, name)
        if name in values
        else ""
        if default is None
        else str(default)
    )
    if not raw and default is None:
        raise ConfigError(f"{name} is required")
    if not _INTEGER_PATTERN.fullmatch(raw):
        raise ConfigError(f"{name} must be an integer")
    try:
        return int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be an integer") from None


def _positive_integer(values: Mapping[str, str], name: str, default: int) -> int:
    value = _integer(values, name, default)
    if value <= 0:
        raise ConfigError(f"{name} must be a positive integer")
    return value


def _valid_email(value: str) -> bool:
    if len(value) > 254 or value.count("@") != 1:
        return False

    local, domain = value.rsplit("@", 1)
    if (
        not local
        or len(local) > 64
        or local.startswith(".")
        or local.endswith(".")
        or ".." in local
        or not _EMAIL_LOCAL_PATTERN.fullmatch(local)
    ):
        return False

    labels = domain.split(".")
    return (
        len(domain) <= 253
        and len(labels) >= 2
        and all(
            label
            and len(label) <= 63
            and _HOST_LABEL_PATTERN.fullmatch(label)
            for label in labels
        )
    )


def _postgresql_url(values: Mapping[str, str], name: str) -> str:
    value = _required(values, name)
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise ConfigError(
            f"{name} must be a complete PostgreSQL URL"
        ) from None

    if (
        parsed.scheme not in {"postgresql", "postgresql+asyncpg"}
        or not parsed.hostname
        or not parsed.path.lstrip("/")
        or any(character.isspace() for character in value)
        or port is not None
        and not 1 <= port <= 65535
    ):
        raise ConfigError(f"{name} must be a complete PostgreSQL URL")
    return value


def _https_url(values: Mapping[str, str], name: str, default: str) -> str:
    value = _value(values, name, default)
    if not value:
        raise ConfigError(f"{name} is required")

    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise ConfigError(f"{name} must be a complete HTTPS URL") from None

    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or "?" in value
        or "#" in value
        or any(character.isspace() for character in value)
        or port is not None
        and not 1 <= port <= 65535
    ):
        raise ConfigError(f"{name} must be a complete HTTPS URL")
    return value


def _gmail_accounts(values: Mapping[str, str]) -> tuple[GmailAccountConfig, ...]:
    raw = _required(values, "GMAIL_ACCOUNTS")
    mailbox_ids = [part.strip() for part in raw.split(",")]
    if not mailbox_ids or any(
        not mailbox_id or not _MAILBOX_ID_PATTERN.fullmatch(mailbox_id)
        for mailbox_id in mailbox_ids
    ):
        raise ConfigError("GMAIL_ACCOUNTS contains an invalid mailbox ID")
    if len(mailbox_ids) != len(set(mailbox_ids)):
        raise ConfigError("GMAIL_ACCOUNTS contains duplicate mailbox IDs")

    accounts = []
    seen_emails: set[str] = set()
    for mailbox_id in mailbox_ids:
        prefix = f"GMAIL_{mailbox_id.upper()}"
        email_name = f"{prefix}_EMAIL"
        token_name = f"{prefix}_REFRESH_TOKEN"
        email = _required(values, email_name)
        refresh_token = _required(values, token_name)
        if not _valid_email(email):
            raise ConfigError(f"{email_name} must be a valid email address")
        normalized_email = email.casefold()
        if normalized_email in seen_emails:
            raise ConfigError(f"{email_name} addresses must be unique")
        seen_emails.add(normalized_email)
        accounts.append(GmailAccountConfig(mailbox_id, email, refresh_token))

    return tuple(accounts)


def _chat_id(values: Mapping[str, str], name: str) -> int:
    value = _integer(values, name)
    if value == 0:
        raise ConfigError(f"{name} must be a valid nonzero chat ID") from None
    return value


def _load_gmail_config(values: Mapping[str, str]) -> GmailConfig:
    _postgresql_url(values, "DATABASE_URL")
    _required(values, "OPENAI_API_KEY")
    _required(values, "OPENAI_MODEL")
    client_id = _required(values, "GMAIL_CLIENT_ID")
    client_secret = _required(values, "GMAIL_CLIENT_SECRET")
    accounts = _gmail_accounts(values)
    poll_interval = _positive_integer(
        values, "GMAIL_POLL_INTERVAL_SECONDS", default=60
    )
    notification_chat_id = _chat_id(values, "GMAIL_NOTIFICATION_CHAT_ID")

    mcp_enabled = _boolean(values, "GMAIL_MCP_ENABLED", default=True)
    mcp_server_url = (
        _https_url(values, "GMAIL_MCP_SERVER_URL", _DEFAULT_MCP_SERVER_URL)
        if mcp_enabled
        else ""
    )
    source_language = _value(values, "EMAIL_SOURCE_LANGUAGE", "es").lower()
    if source_language not in {"en", "ru", "es"}:
        raise ConfigError("EMAIL_SOURCE_LANGUAGE must be one of en, ru, es")

    return GmailConfig(
        accounts=accounts,
        client_id=client_id,
        client_secret=client_secret,
        poll_interval_seconds=poll_interval,
        notification_chat_id=notification_chat_id,
        mcp_enabled=mcp_enabled,
        mcp_server_url=mcp_server_url,
        source_language=source_language,
    )


def load_config(environ: Mapping[str, str] | None = None) -> AppConfig:
    values = os.environ if environ is None else environ
    bot_token = _required(values, "BOT_TOKEN")
    archive_url = _required(values, "ARCHIVE_URL")
    archive_folder_id = _required(values, "ARCHIVE_FOLDER_ID")
    gmail_enabled = _boolean(values, "GMAIL_ENABLED", default=False)
    gmail = _load_gmail_config(values) if gmail_enabled else None

    return AppConfig(
        bot_token=bot_token,
        archive_url=archive_url,
        archive_folder_id=archive_folder_id,
        archive_api_key=_value(values, "ARCHIVE_API_KEY"),
        openai_api_key=_value(values, "OPENAI_API_KEY"),
        openai_model=_value(values, "OPENAI_MODEL"),
        tg_local_server=_value(values, "TG_LOCAL_SERVER"),
        database_url=_value(values, "DATABASE_URL"),
        gmail=gmail,
    )

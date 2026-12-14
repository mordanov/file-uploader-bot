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

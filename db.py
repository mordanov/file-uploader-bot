import logging

import asyncpg

logger = logging.getLogger(__name__)


def _dsn(database_url: str) -> str:
    if database_url.startswith("postgresql+asyncpg://"):
        return "postgresql://" + database_url[len("postgresql+asyncpg://"):]
    return database_url


async def create_pool(database_url: str) -> asyncpg.Pool:
    return await asyncpg.create_pool(_dsn(database_url))


async def init_db(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS processed_emails (
                id bigserial PRIMARY KEY,
                mailbox_identity text NOT NULL,
                gmail_message_id text NOT NULL,
                processed_at timestamptz NOT NULL DEFAULT now(),
                UNIQUE (mailbox_identity, gmail_message_id)
            )
        """)
        await conn.execute("""
            CREATE TABLE IF NOT EXISTS chat_languages (
                chat_id bigint PRIMARY KEY,
                language text NOT NULL,
                updated_at timestamptz NOT NULL DEFAULT now()
            )
        """)
    logger.info("Database tables verified")


async def is_processed(pool: asyncpg.Pool, mailbox_identity: str, gmail_message_id: str) -> bool:
    row = await pool.fetchrow(
        "SELECT 1 FROM processed_emails WHERE mailbox_identity=$1 AND gmail_message_id=$2",
        mailbox_identity, gmail_message_id,
    )
    return row is not None


async def mark_processed(pool: asyncpg.Pool, mailbox_identity: str, gmail_message_id: str) -> None:
    await pool.execute(
        "INSERT INTO processed_emails (mailbox_identity, gmail_message_id) VALUES ($1, $2)"
        " ON CONFLICT DO NOTHING",
        mailbox_identity, gmail_message_id,
    )


async def get_chat_language(pool: asyncpg.Pool, chat_id: int, default: str = "ru") -> str:
    row = await pool.fetchrow(
        "SELECT language FROM chat_languages WHERE chat_id=$1", chat_id
    )
    return row["language"] if row else default


async def set_chat_language(pool: asyncpg.Pool, chat_id: int, language: str) -> None:
    await pool.execute(
        "INSERT INTO chat_languages (chat_id, language, updated_at) VALUES ($1, $2, now())"
        " ON CONFLICT (chat_id) DO UPDATE SET language=EXCLUDED.language, updated_at=now()",
        chat_id, language,
    )


async def ensure_chat_language(pool: asyncpg.Pool, chat_id: int, language_code: str | None) -> None:
    """Set language from Telegram's language_code only if no preference is stored yet."""
    row = await pool.fetchrow(
        "SELECT 1 FROM chat_languages WHERE chat_id=$1", chat_id
    )
    if row:
        return
    lang = (language_code or "")[:2].lower()
    if lang not in {"en", "ru", "es"}:
        lang = "ru"
    await set_chat_language(pool, chat_id, lang)

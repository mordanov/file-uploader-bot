"""Background Gmail polling worker: fetch → deduplicate → deliver to Telegram."""
import io
import logging

from openai import AsyncOpenAI
from telegram.ext import ContextTypes

import db
import gmail_client
import translation
from config import AppConfig, GmailAccountConfig

logger = logging.getLogger(__name__)

_LANG_FLAGS = {"en": "🇬🇧", "ru": "🇷🇺", "es": "🇪🇸"}
_MAX_TG_TEXT = 4096


def _format_header(email: dict) -> str:
    return (
        f"📧 <b>New email</b>\n"
        f"From: {_esc(email['sender'])}\n"
        f"To: {_esc(email['mailbox_email'])}\n"
        f"Subject: <b>{_esc(email['subject'])}</b>"
    )


def _esc(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _split_text(text: str, limit: int = _MAX_TG_TEXT) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks = []
    while text:
        chunks.append(text[:limit])
        text = text[limit:]
    return chunks


async def _deliver_email(
    email: dict,
    chat_id: int,
    target_lang: str,
    source_lang: str,
    openai_client: AsyncOpenAI,
    openai_model: str,
    bot,
) -> None:
    header = _format_header(email)
    body = email["body"]

    if body and source_lang != target_lang:
        translated = await translation.translate(
            openai_client, openai_model, body, source_lang, target_lang
        )
        source_flag = _LANG_FLAGS.get(source_lang, "")
        target_flag = _LANG_FLAGS.get(target_lang, "")
        body_block = (
            f"\n{source_flag} <b>Original:</b>\n{_esc(body)}\n\n"
            f"{target_flag} <b>Translation:</b>\n{_esc(translated)}"
        )
    elif body:
        body_block = f"\n\n{_esc(body)}"
    else:
        body_block = ""

    full_message = header + body_block
    for chunk in _split_text(full_message):
        await bot.send_message(chat_id=chat_id, text=chunk, parse_mode="HTML")

    for attachment in email.get("attachments", []):
        try:
            await bot.send_document(
                chat_id=chat_id,
                document=io.BytesIO(attachment["data"]),
                filename=attachment["filename"],
            )
        except Exception as e:
            logger.warning("Failed to send attachment %s: %s", attachment["filename"], e)


async def _poll_account(
    account: GmailAccountConfig,
    config: AppConfig,
    pool,
    bot,
) -> None:
    assert config.gmail is not None
    gmail_cfg = config.gmail

    try:
        access_token = await gmail_client.get_access_token(gmail_cfg, account)
    except Exception as e:
        logger.error("Token refresh failed for %s: %s", account.mailbox_id, e)
        return

    try:
        message_ids = await gmail_client.list_inbox_message_ids(access_token)
    except Exception as e:
        logger.error("Failed to list messages for %s: %s", account.mailbox_id, e)
        return

    openai_client = AsyncOpenAI(api_key=config.openai_api_key)
    chat_id = gmail_cfg.notification_chat_id

    for msg_id in message_ids:
        if await db.is_processed(pool, account.mailbox_id, msg_id):
            continue

        try:
            msg_data = await gmail_client.get_message_raw(access_token, msg_id)
            email = await gmail_client.parse_email(gmail_cfg, account, access_token, msg_data)
        except Exception as e:
            logger.error(
                "Failed to fetch/parse message %s from %s: %s", msg_id, account.mailbox_id, e
            )
            continue

        try:
            target_lang = await db.get_chat_language(pool, chat_id)
            await _deliver_email(
                email,
                chat_id,
                target_lang,
                gmail_cfg.source_language,
                openai_client,
                config.openai_model,
                bot,
            )
            await db.mark_processed(pool, account.mailbox_id, msg_id)
            logger.info(
                "Delivered message %s from %s (subject: %s)",
                msg_id, account.mailbox_id, email["subject"],
            )
        except Exception as e:
            logger.error(
                "Failed to deliver message %s from %s: %s", msg_id, account.mailbox_id, e
            )


async def gmail_poll_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    config: AppConfig = context.bot_data["config"]
    pool = context.bot_data.get("db_pool")
    if not config.gmail or not pool:
        return

    for account in config.gmail.accounts:
        try:
            await _poll_account(account, config, pool, context.bot)
        except Exception:
            logger.exception("Unexpected error polling mailbox %s", account.mailbox_id)

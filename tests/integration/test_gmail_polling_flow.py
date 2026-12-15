"""Integration test: full email polling flow (all external APIs mocked)."""
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import gmail_polling


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_parsed_email(msg_id="msg001", mailbox_id="vera", email="v@t.com",
                       subject="Hola", body="Hola, esto es una prueba",
                       attachments=None):
    return {
        "mailbox_id": mailbox_id,
        "mailbox_email": email,
        "message_id": msg_id,
        "subject": subject,
        "sender": "School <school@t.com>",
        "date": "2026-01-01 10:00",
        "body": body,
        "attachments": attachments or [],
    }


def _make_pool():
    pool = MagicMock()
    pool.fetchrow = AsyncMock(return_value=None)
    pool.execute = AsyncMock()
    return pool


def _make_bot():
    bot = MagicMock()
    bot.send_message = AsyncMock()
    bot.send_document = AsyncMock()
    return bot


def _make_context(pool=None, config=None):
    """Context for gmail_poll_job which reads ctx.bot_data."""
    ctx = MagicMock()
    ctx.bot = _make_bot()
    bot_data = {}
    if pool is not None:
        bot_data["db_pool"] = pool
    if config is not None:
        bot_data["config"] = config
    ctx.bot_data = bot_data
    return ctx


def _make_config(source_language="es"):
    config = MagicMock()
    config.openai_api_key = "test-key"
    config.openai_model = "gpt-4o-mini"
    config.gmail = MagicMock()
    config.gmail.source_language = source_language
    config.gmail.notification_chat_id = -1001234567890
    acc = MagicMock()
    acc.mailbox_id = "vera"
    acc.email = "v@t.com"
    acc.refresh_token = "refresh"
    config.gmail.accounts = [acc]
    config.gmail.client_id = "cid"
    config.gmail.client_secret = "csec"
    return config


def _poll_account_patches(
    access_token="tok",
    message_ids=None,
    is_processed=False,
    raw_msg=None,
    parsed=None,
    target_lang="ru",
    translate_return=None,
):
    """Return a list of context-manager patches for _poll_account."""
    if message_ids is None:
        message_ids = ["msg001"]
    if raw_msg is None:
        raw_msg = {"id": "msg001", "payload": {}}

    patches = [
        patch("gmail_polling.gmail_client.get_access_token", new_callable=AsyncMock, return_value=access_token),
        patch("gmail_polling.gmail_client.list_inbox_message_ids", new_callable=AsyncMock, return_value=message_ids),
        patch("gmail_polling.db.is_processed", new_callable=AsyncMock, return_value=is_processed),
        patch("gmail_polling.gmail_client.get_message_raw", new_callable=AsyncMock, return_value=raw_msg),
        patch("gmail_polling.gmail_client.parse_email", new_callable=AsyncMock, return_value=parsed),
        patch("gmail_polling.db.get_chat_language", new_callable=AsyncMock, return_value=target_lang),
        patch("gmail_polling.db.mark_processed", new_callable=AsyncMock),
    ]
    if translate_return is not None:
        patches.append(
            patch("gmail_polling.translation.translate", new_callable=AsyncMock, return_value=translate_return)
        )
    return patches


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_new_email_delivered_to_telegram_and_marked_processed():
    pool = _make_pool()
    config = _make_config()
    bot = _make_bot()
    parsed = _make_parsed_email()

    with patch("gmail_polling.gmail_client.get_access_token", new_callable=AsyncMock, return_value="tok"), \
         patch("gmail_polling.gmail_client.list_inbox_message_ids", new_callable=AsyncMock, return_value=["msg001"]), \
         patch("gmail_polling.db.is_processed", new_callable=AsyncMock, return_value=False), \
         patch("gmail_polling.gmail_client.get_message_raw", new_callable=AsyncMock, return_value={"id": "msg001"}), \
         patch("gmail_polling.gmail_client.parse_email", new_callable=AsyncMock, return_value=parsed), \
         patch("gmail_polling.db.get_chat_language", new_callable=AsyncMock, return_value="ru"), \
         patch("gmail_polling.translation.translate", new_callable=AsyncMock, return_value="Привет, это тест"), \
         patch("gmail_polling.db.mark_processed", new_callable=AsyncMock) as mock_mark:

        await gmail_polling._poll_account(config.gmail.accounts[0], config, pool, bot)

    bot.send_message.assert_called()
    mock_mark.assert_awaited_once()


@pytest.mark.asyncio
async def test_already_processed_email_not_delivered():
    pool = _make_pool()
    config = _make_config()
    bot = _make_bot()

    with patch("gmail_polling.gmail_client.get_access_token", new_callable=AsyncMock, return_value="tok"), \
         patch("gmail_polling.gmail_client.list_inbox_message_ids", new_callable=AsyncMock, return_value=["msg001"]), \
         patch("gmail_polling.db.is_processed", new_callable=AsyncMock, return_value=True), \
         patch("gmail_polling.gmail_client.get_message_raw", new_callable=AsyncMock) as mock_raw, \
         patch("gmail_polling.gmail_client.parse_email", new_callable=AsyncMock) as mock_parse, \
         patch("gmail_polling.db.mark_processed", new_callable=AsyncMock) as mock_mark:

        await gmail_polling._poll_account(config.gmail.accounts[0], config, pool, bot)

    mock_raw.assert_not_awaited()
    mock_parse.assert_not_awaited()
    mock_mark.assert_not_awaited()
    bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_no_translation_when_source_equals_target():
    pool = _make_pool()
    config = _make_config(source_language="ru")
    bot = _make_bot()
    parsed = _make_parsed_email(body="Привет")

    with patch("gmail_polling.gmail_client.get_access_token", new_callable=AsyncMock, return_value="tok"), \
         patch("gmail_polling.gmail_client.list_inbox_message_ids", new_callable=AsyncMock, return_value=["msg001"]), \
         patch("gmail_polling.db.is_processed", new_callable=AsyncMock, return_value=False), \
         patch("gmail_polling.gmail_client.get_message_raw", new_callable=AsyncMock, return_value={"id": "msg001"}), \
         patch("gmail_polling.gmail_client.parse_email", new_callable=AsyncMock, return_value=parsed), \
         patch("gmail_polling.db.get_chat_language", new_callable=AsyncMock, return_value="ru"), \
         patch("gmail_polling.translation.translate", new_callable=AsyncMock) as mock_translate, \
         patch("gmail_polling.db.mark_processed", new_callable=AsyncMock):

        await gmail_polling._poll_account(config.gmail.accounts[0], config, pool, bot)

    mock_translate.assert_not_awaited()


@pytest.mark.asyncio
async def test_attachments_sent_as_documents():
    pool = _make_pool()
    config = _make_config()
    bot = _make_bot()
    parsed = _make_parsed_email(attachments=[
        {"filename": "invoice.pdf", "mime_type": "application/pdf", "data": b"PDF"},
    ])

    with patch("gmail_polling.gmail_client.get_access_token", new_callable=AsyncMock, return_value="tok"), \
         patch("gmail_polling.gmail_client.list_inbox_message_ids", new_callable=AsyncMock, return_value=["msg001"]), \
         patch("gmail_polling.db.is_processed", new_callable=AsyncMock, return_value=False), \
         patch("gmail_polling.gmail_client.get_message_raw", new_callable=AsyncMock, return_value={"id": "msg001"}), \
         patch("gmail_polling.gmail_client.parse_email", new_callable=AsyncMock, return_value=parsed), \
         patch("gmail_polling.db.get_chat_language", new_callable=AsyncMock, return_value="ru"), \
         patch("gmail_polling.translation.translate", new_callable=AsyncMock, return_value="translation"), \
         patch("gmail_polling.db.mark_processed", new_callable=AsyncMock):

        await gmail_polling._poll_account(config.gmail.accounts[0], config, pool, bot)

    bot.send_document.assert_called_once()
    send_doc_kwargs = bot.send_document.call_args
    assert "invoice.pdf" in str(send_doc_kwargs)


@pytest.mark.asyncio
async def test_one_mailbox_failure_does_not_stop_second():
    pool = _make_pool()
    config = _make_config()
    acc2 = MagicMock()
    acc2.mailbox_id = "taisia"
    acc2.email = "t@t.com"
    acc2.refresh_token = "refresh2"
    config.gmail.accounts = [config.gmail.accounts[0], acc2]
    ctx = _make_context(pool=pool, config=config)

    poll_calls = 0

    async def _side_effect(account, cfg, pool, bot):
        nonlocal poll_calls
        poll_calls += 1
        if account.mailbox_id == "vera":
            raise Exception("network error for vera")

    with patch("gmail_polling._poll_account", side_effect=_side_effect):
        await gmail_polling.gmail_poll_job(ctx)

    assert poll_calls == 2


@pytest.mark.asyncio
async def test_original_body_preserved_in_message():
    pool = _make_pool()
    config = _make_config()
    bot = _make_bot()

    original_body = "Hola, la reunión se canceló."
    parsed = _make_parsed_email(body=original_body)
    sent_texts: list[str] = []

    async def capture_send(chat_id, text, **kwargs):
        sent_texts.append(text)

    bot.send_message = capture_send

    with patch("gmail_polling.gmail_client.get_access_token", new_callable=AsyncMock, return_value="tok"), \
         patch("gmail_polling.gmail_client.list_inbox_message_ids", new_callable=AsyncMock, return_value=["msg001"]), \
         patch("gmail_polling.db.is_processed", new_callable=AsyncMock, return_value=False), \
         patch("gmail_polling.gmail_client.get_message_raw", new_callable=AsyncMock, return_value={"id": "msg001"}), \
         patch("gmail_polling.gmail_client.parse_email", new_callable=AsyncMock, return_value=parsed), \
         patch("gmail_polling.db.get_chat_language", new_callable=AsyncMock, return_value="ru"), \
         patch("gmail_polling.translation.translate", new_callable=AsyncMock, return_value="Собрание отменено."), \
         patch("gmail_polling.db.mark_processed", new_callable=AsyncMock):

        await gmail_polling._poll_account(config.gmail.accounts[0], config, pool, bot)

    combined = " ".join(sent_texts)
    assert original_body in combined, "Original body must be preserved in the message"


@pytest.mark.asyncio
async def test_translation_failure_does_not_block_delivery():
    """The real translate() catches exceptions and returns original text; email is still delivered."""
    pool = _make_pool()
    config = _make_config()
    bot = _make_bot()
    parsed = _make_parsed_email(body="Hola")

    with patch("gmail_polling.gmail_client.get_access_token", new_callable=AsyncMock, return_value="tok"), \
         patch("gmail_polling.gmail_client.list_inbox_message_ids", new_callable=AsyncMock, return_value=["msg001"]), \
         patch("gmail_polling.db.is_processed", new_callable=AsyncMock, return_value=False), \
         patch("gmail_polling.gmail_client.get_message_raw", new_callable=AsyncMock, return_value={"id": "msg001"}), \
         patch("gmail_polling.gmail_client.parse_email", new_callable=AsyncMock, return_value=parsed), \
         patch("gmail_polling.db.get_chat_language", new_callable=AsyncMock, return_value="ru"), \
         patch("gmail_polling.translation.translate", new_callable=AsyncMock, return_value="Hola"), \
         patch("gmail_polling.db.mark_processed", new_callable=AsyncMock) as mock_mark:

        await gmail_polling._poll_account(config.gmail.accounts[0], config, pool, bot)

    bot.send_message.assert_called()
    mock_mark.assert_awaited_once()

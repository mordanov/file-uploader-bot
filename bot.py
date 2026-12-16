import asyncio
import base64
import logging
import mimetypes
import time
from pathlib import Path
import aiohttp
from urllib.parse import unquote
from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)
from dotenv import load_dotenv

from config import load_config
import voice

load_dotenv()
CONFIG = load_config()

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

BOT_TOKEN = CONFIG.bot_token
ARCHIVE_URL = CONFIG.archive_url
ARCHIVE_FOLDER_ID = CONFIG.archive_folder_id
ARCHIVE_API_KEY = CONFIG.archive_api_key
OPENAI_API_KEY = CONFIG.openai_api_key
TG_LOCAL_SERVER = CONFIG.tg_local_server

_LANGUAGE_LABELS = {"en": "🇬🇧 English", "ru": "🇷🇺 Русский", "es": "🇪🇸 Español"}


async def ocr_pdf_name(pdf_bytes: bytes) -> str | None:
    try:
        import fitz
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        img_bytes = doc[0].get_pixmap(dpi=150).tobytes("png")
    except Exception as e:
        logger.warning("PDF render failed: %s", e)
        return None
    try:
        from openai import AsyncOpenAI
        resp = await AsyncOpenAI(api_key=OPENAI_API_KEY).chat.completions.create(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": [
                {"type": "text", "text": (
                    "What is this document? Reply with ONLY a short filename (no extension, no explanation). "
                    "Use the document title or its type + key identifier. Max 80 characters. No slashes. "
                    "Keep the original language — do not transliterate."
                )},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{base64.b64encode(img_bytes).decode()}"}},
            ]}],
            max_tokens=80,
        )
        name = unquote(resp.choices[0].message.content.strip().strip("\"'"))
        name = "".join(ch for ch in name if ch not in '/\\\0')
        return name or None
    except Exception as e:
        logger.warning("OCR name extraction failed: %s", e)
        return None


MB = 1024 * 1024
MAX_FILE_BYTES = 100 * MB
MAX_AUDIO_BYTES = 25 * MB  # OpenAI transcription upload limit
# The local Bot API server answers getFile only after fetching the whole file from Telegram.
GET_FILE_TIMEOUT = 900


async def _download_tg_file(tg_file) -> bytes:
    """Download via aiohttp to avoid httpx encoding ':' as '%3A' in local-server paths."""
    if not TG_LOCAL_SERVER:
        return bytes(await tg_file.download_as_bytearray())
    url = tg_file.file_path
    if url.startswith("/"):  # --local mode: absolute path on the shared volume
        return await asyncio.to_thread(Path(url).read_bytes)
    async with aiohttp.ClientSession() as session:
        async with session.get(url) as resp:
            if resp.status != 200:
                logger.error("File download %s -> %s: %s", url.replace(BOT_TOKEN, "<token>"), resp.status, (await resp.text())[:300])
            resp.raise_for_status()
            return await resp.read()


async def handle_audio(msg, audio, context: ContextTypes.DEFAULT_TYPE):
    """Reply with the Spanish transcript and a cleaned-up Russian translation; audio is not archived."""
    if not OPENAI_API_KEY:
        await msg.reply_text("⚠️ OPENAI_API_KEY не задан — расшифровка недоступна")
        return
    size = audio.file_size or 0
    logger.info("Audio received: chat=%s name=%s size=%.1f MB", msg.chat_id, getattr(audio, "file_name", None), size / MB)
    if size > MAX_AUDIO_BYTES:
        logger.warning("Audio rejected: %.1f MB exceeds the %d MB transcription limit", size / MB, MAX_AUDIO_BYTES // MB)
        await msg.reply_text(
            f"⚠️ Аудио слишком большое: {size / MB:.1f} МБ. "
            f"Максимальный размер для расшифровки — {MAX_AUDIO_BYTES // MB} МБ."
        )
        return
    try:
        started = time.monotonic()
        tg_file = await context.bot.get_file(audio.file_id, read_timeout=GET_FILE_TIMEOUT)
        data = await _download_tg_file(tg_file)
        filename = getattr(audio, "file_name", None) or tg_file.file_path.split("/")[-1]
        logger.info("Audio downloaded: %s (%.1f MB) in %.1fs", filename, len(data) / MB, time.monotonic() - started)

        from openai import AsyncOpenAI
        client = AsyncOpenAI(api_key=OPENAI_API_KEY)
        started = time.monotonic()
        transcript = await voice.transcribe(client, data, filename)
        logger.info("Audio transcribed: %s (%d chars) in %.1fs", filename, len(transcript or ""), time.monotonic() - started)
        if not transcript:
            logger.warning("Audio %s: empty transcript", filename)
            await msg.reply_text("⚠️ Не удалось распознать речь")
            return
        started = time.monotonic()
        translation = await voice.translate_ru(client, transcript)
        logger.info("Audio translated: %s (%d chars) in %.1fs", filename, len(translation or ""), time.monotonic() - started)
    except Exception as e:
        logger.exception("Audio processing failed")
        await msg.reply_text(f"⚠️ Ошибка обработки аудио: {e}")
        return

    text = f"🇪🇸 Оригинал:\n{transcript}\n\n🇷🇺 Перевод:\n{translation}"
    for chunk in voice.split_message(text):
        await msg.reply_text(chunk)


async def handle_channel_post(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg:
        return

    # Initialize language from Telegram's language_code for new chats
    pool = context.application.bot_data.get("db_pool")
    if pool and msg.from_user:
        from db import ensure_chat_language
        await ensure_chat_language(pool, msg.chat_id, msg.from_user.language_code)

    audio = voice.audio_attachment(msg)
    if audio:
        await handle_audio(msg, audio, context)
        return

    file_obj = msg.document or msg.video
    if msg.photo:
        file_obj = msg.photo[-1]  # largest size

    if not file_obj:
        return

    size = getattr(file_obj, "file_size", 0) or 0
    logger.info("File received: chat=%s name=%s size=%.1f MB", msg.chat_id, getattr(file_obj, "file_name", None), size / MB)
    if size > MAX_FILE_BYTES:
        logger.warning("File too large (%.1f MB, limit %d MB), skipping", size / MB, MAX_FILE_BYTES // MB)
        await context.bot.send_message(chat_id=msg.chat_id, text="⚠️ Размер файла слишком большой (более 100 MB) и не может быть загружен.")
        return

    started = time.monotonic()
    try:
        tg_file = await context.bot.get_file(file_obj.file_id, read_timeout=GET_FILE_TIMEOUT)
        file_bytes = await _download_tg_file(tg_file)
    except Exception as e:
        logger.exception("File download failed")
        await context.bot.send_message(chat_id=msg.chat_id, text=f"⚠️ Не удалось получить файл: {e}")
        return
    filename = unquote(getattr(file_obj, "file_name", None) or tg_file.file_path.split("/")[-1])
    logger.info("File downloaded: %s (%.1f MB) in %.1fs", filename, len(file_bytes) / MB, time.monotonic() - started)

    if OPENAI_API_KEY and filename.upper().startswith("DOC") and filename.lower().endswith(".pdf"):
        extracted = await ocr_pdf_name(bytes(file_bytes))
        if extracted:
            logger.info("OCR renamed %s → %s", filename, extracted)
            filename = extracted + ".pdf"

    if len(filename) > 255:
        ext = filename[filename.rfind("."):] if "." in filename else ""
        filename = filename[:255 - len(ext)] + ext

    headers = {"X-API-Key": ARCHIVE_API_KEY} if ARCHIVE_API_KEY else {}

    async with aiohttp.ClientSession() as session:
        content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        with aiohttp.MultipartWriter("form-data") as mp:
            mp.append(bytes(file_bytes), {
                "Content-Type": content_type,
                "Content-Disposition": f'form-data; name="file"; filename="{filename}"',
            })
            mp.append(ARCHIVE_FOLDER_ID, {
                "Content-Disposition": 'form-data; name="folder_id"',
            })
        logger.info("Uploading %s (%.1f MB) to archive folder %s", filename, len(file_bytes) / MB, ARCHIVE_FOLDER_ID)
        started = time.monotonic()
        async with session.post(ARCHIVE_URL, data=mp, headers=headers) as resp:
            elapsed = time.monotonic() - started
            if resp.status >= 400:
                logger.error("Upload failed: %s (HTTP %s, %.1fs) %s", filename, resp.status, elapsed, (await resp.text())[:500])
            else:
                logger.info("Uploaded %s → %s (HTTP %s, %.1fs)", filename, ARCHIVE_FOLDER_ID, resp.status, elapsed)
                await context.bot.send_message(chat_id=msg.chat_id, text=f"✓ {filename} saved to archive")


async def cmd_language(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    pool = context.application.bot_data.get("db_pool")
    if not pool:
        await update.message.reply_text("Language settings require Gmail integration to be enabled.")
        return
    # /language en  or  /language ru  or  /language es
    if context.args:
        lang = context.args[0].lower()
        if lang not in _LANGUAGE_LABELS:
            await update.message.reply_text(f"Unsupported language. Use: {', '.join(_LANGUAGE_LABELS)}")
            return
        from db import set_chat_language
        await set_chat_language(pool, update.message.chat_id, lang)
        await update.message.reply_text(f"Translation language set to {_LANGUAGE_LABELS[lang]}.")
        return
    from db import get_chat_language
    current = await get_chat_language(pool, update.message.chat_id) or "ru"
    keyboard = [[InlineKeyboardButton(label, callback_data=f"lang:{code}")] for code, label in _LANGUAGE_LABELS.items()]
    await update.message.reply_text(
        f"Current language: {_LANGUAGE_LABELS.get(current, current)}\nSelect a new language:",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )


async def handle_language_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    language = query.data.split(":", 1)[1]
    if language not in _LANGUAGE_LABELS:
        await query.edit_message_text("Unknown language.")
        return
    pool = context.application.bot_data.get("db_pool")
    if pool:
        from db import set_chat_language
        await set_chat_language(pool, query.message.chat_id, language)
    label = _LANGUAGE_LABELS[language]
    await query.edit_message_text(f"Translation language set to {label}.")


async def cmd_gmail_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not CONFIG.gmail or not CONFIG.gmail.mcp_enabled:
        await update.message.reply_text("Gmail search is not enabled.")
        return
    query = " ".join(context.args or [])
    if not query:
        await update.message.reply_text("Usage: /search <query>")
        return

    await update.message.reply_text("🔍 Searching…")
    try:
        from gmail_mcp import handle_search
        results = await handle_search(query, CONFIG)
    except Exception as e:
        logger.exception("Gmail search failed")
        await update.message.reply_text(f"⚠️ Search failed: {e}")
        return

    pool = context.application.bot_data.get("db_pool")
    target_lang = None
    if pool:
        from db import get_chat_language
        target_lang = await get_chat_language(pool, update.message.chat_id)

    if target_lang:
        from openai import AsyncOpenAI
        from translation import translate
        client = AsyncOpenAI(api_key=OPENAI_API_KEY)
        translated = []
        for result in results:
            translated.append(await translate(client, CONFIG.openai_model, result, "auto", target_lang))
        results = translated

    for result in results:
        for chunk in _split_text(result):
            await update.message.reply_text(chunk)


def _split_text(text: str, limit: int = 4096) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks = []
    while text:
        chunks.append(text[:limit])
        text = text[limit:]
    return chunks


_BOT_COMMANDS = [
    BotCommand("language", "Set translation language (e.g. /language en)"),
    BotCommand("search", "Search Gmail inbox (e.g. /search invoice)"),
]


async def _post_init(app) -> None:
    await app.bot.set_my_commands(_BOT_COMMANDS)
    app.bot_data["config"] = CONFIG
    if CONFIG.gmail and CONFIG.database_url:
        from db import create_pool, init_db
        pool = await create_pool(CONFIG.database_url)
        await init_db(pool)
        app.bot_data["db_pool"] = pool
        logger.info("Database pool initialized")

        from gmail_polling import gmail_poll_job
        app.job_queue.run_repeating(
            gmail_poll_job,
            interval=CONFIG.gmail.poll_interval_seconds,
            first=10,
        )
        logger.info(
            "Gmail polling scheduled every %ds for %d account(s)",
            CONFIG.gmail.poll_interval_seconds,
            len(CONFIG.gmail.accounts),
        )


async def _post_shutdown(app) -> None:
    pool = app.bot_data.get("db_pool")
    if pool:
        await pool.close()
        logger.info("Database pool closed")


def main():
    builder = ApplicationBuilder().token(BOT_TOKEN)
    if TG_LOCAL_SERVER:
        base_url = TG_LOCAL_SERVER.rstrip("/")
        builder = builder.base_url(f"{base_url}/bot").base_file_url(f"{base_url}/file/bot")
    else:
        logger.warning("TG_LOCAL_SERVER is not set; Telegram Bot API limits downloads to 20 MB")
    app = (
        builder
        .post_init(_post_init)
        .post_shutdown(_post_shutdown)
        .build()
    )
    app.add_handler(CommandHandler("language", cmd_language))
    app.add_handler(CommandHandler("search", cmd_gmail_search))
    app.add_handler(CallbackQueryHandler(handle_language_callback, pattern=r"^lang:"))
    app.add_handler(MessageHandler(filters.ChatType.GROUPS, handle_channel_post))
    app.run_polling()


if __name__ == "__main__":
    main()

import asyncio
from types import SimpleNamespace as NS

import bot


class FakeBot:
    def __init__(self, payload=b"file"):
        self.payload = payload
        self.messages = []

    async def get_file(self, file_id, **kwargs):
        async def download():
            return bytearray(self.payload)

        return NS(file_path=f"files/{file_id}", download_as_bytearray=download)

    async def send_message(self, chat_id, text):
        self.messages.append((chat_id, text))


class FakeMessage:
    def __init__(self, **attachments):
        self.chat_id = -100123
        self.voice = None
        self.audio = None
        self.document = None
        self.video = None
        self.photo = []
        self.replies = []
        self.__dict__.update(attachments)

    async def reply_text(self, text):
        self.replies.append(text)


def test_audio_over_20_mb_reaches_transcription(monkeypatch):
    telegram = FakeBot(payload=b"audio")
    audio = NS(file_id="large-audio.ogg", file_name="voice.ogg", file_size=21 * 1024 * 1024)
    msg = FakeMessage()

    async def transcribe(client, data, filename):
        assert data == b"audio"
        assert filename == "voice.ogg"
        return "hola"

    async def translate_ru(client, text):
        assert text == "hola"
        return "привет"

    monkeypatch.setattr(bot.voice, "transcribe", transcribe)
    monkeypatch.setattr(bot.voice, "translate_ru", translate_ru)

    asyncio.run(bot.handle_audio(msg, audio, NS(bot=telegram)))

    assert msg.replies == ["🇪🇸 Оригинал:\nhola\n\n🇷🇺 Перевод:\nпривет"]


def test_audio_over_25_mb_is_rejected_with_clear_message(monkeypatch):
    telegram = FakeBot()
    audio = NS(file_id="huge.mp3", file_name="huge.mp3", file_size=30 * 1024 * 1024)
    msg = FakeMessage()

    async def fail(*args, **kwargs):
        raise AssertionError("must not download or transcribe oversized audio")

    monkeypatch.setattr(telegram, "get_file", fail)
    monkeypatch.setattr(bot.voice, "transcribe", fail)

    asyncio.run(bot.handle_audio(msg, audio, NS(bot=telegram)))

    assert len(msg.replies) == 1
    assert "30.0 МБ" in msg.replies[0] and "25 МБ" in msg.replies[0]


def test_document_over_20_mb_reaches_archive(monkeypatch):
    document = NS(
        file_id="large-document",
        file_name="report%20final.pdf",
        file_size=21 * 1024 * 1024,
        mime_type="application/pdf",
    )
    telegram = FakeBot(payload=b"pdf")
    upload = {}

    class Response:
        status = 201

        async def text(self):
            return ""

    class Request:
        async def __aenter__(self):
            return Response()

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        def post(self, url, data, headers):
            upload.update(url=url, data=data, headers=headers)
            return Request()

    monkeypatch.setattr(bot.aiohttp, "ClientSession", Session)

    update = NS(message=FakeMessage(document=document))
    asyncio.run(bot.handle_channel_post(update, NS(bot=telegram, application=NS(bot_data={}))))

    assert upload["url"] == "https://archive.example/upload"
    assert upload["headers"] == {"X-API-Key": "test-archive-key"}
    assert telegram.messages == [(-100123, "✓ report final.pdf saved to archive")]


def test_local_server_url_is_used_for_polling_and_downloads(monkeypatch):
    configured = {}

    class Application:
        def add_handler(self, handler):
            configured["handler"] = handler

        def run_polling(self):
            configured["polling"] = True

    class Builder:
        def token(self, token):
            configured["token"] = token
            return self

        def base_url(self, url):
            configured["base_url"] = url
            return self

        def base_file_url(self, url):
            configured["base_file_url"] = url
            return self

        def post_init(self, fn):
            return self

        def post_shutdown(self, fn):
            return self

        def build(self):
            return Application()

    monkeypatch.setattr(bot, "ApplicationBuilder", Builder)
    monkeypatch.setattr(bot, "TG_LOCAL_SERVER", "http://telegram-bot-api:8081/")

    bot.main()

    assert configured["base_url"] == "http://telegram-bot-api:8081/bot"
    assert configured["base_file_url"] == "http://telegram-bot-api:8081/file/bot"
    assert configured["polling"] is True

import asyncio
import os
from types import SimpleNamespace as NS

os.environ.setdefault("BOT_TOKEN", "test-token")
os.environ.setdefault("ARCHIVE_URL", "https://archive.example/upload")
os.environ.setdefault("ARCHIVE_FOLDER_ID", "1")
os.environ.setdefault("OPENAI_API_KEY", "test-key")

import bot


class FakeBot:
    async def get_file(self, file_id):
        return NS(file_path=f"voice/{file_id}.ogg", download_as_bytearray=self.download)

    async def download(self):
        return bytearray(b"audio")


class FakeMessage:
    def __init__(self):
        self.replies = []

    async def reply_text(self, text):
        self.replies.append(text)


def test_audio_over_20_mb_is_processed_when_local_server_downloads_it(monkeypatch):
    msg = FakeMessage()
    audio = NS(file_id="large-audio", file_size=21 * 1024 * 1024)

    async def transcribe(client, data, filename):
        assert data == b"audio"
        assert filename == "large-audio.ogg"
        return "hola"

    async def translate_ru(client, text):
        assert text == "hola"
        return "привет"

    monkeypatch.setattr(bot.voice, "transcribe", transcribe)
    monkeypatch.setattr(bot.voice, "translate_ru", translate_ru)

    asyncio.run(bot.handle_audio(msg, audio, NS(bot=FakeBot())))

    assert msg.replies == ["🇪🇸 Оригинал:\nhola\n\n🇷🇺 Перевод:\nпривет"]

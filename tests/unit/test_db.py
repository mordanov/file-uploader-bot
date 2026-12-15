import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import db


def _make_pool(fetch_one_result=None, execute_result=None):
    pool = MagicMock()
    pool.fetchrow = AsyncMock(return_value=fetch_one_result)
    pool.execute = AsyncMock(return_value=execute_result)
    # init_db uses acquire() — provide a conn for that path too
    conn = MagicMock()
    conn.__aenter__ = AsyncMock(return_value=conn)
    conn.__aexit__ = AsyncMock(return_value=False)
    conn.execute = AsyncMock()
    pool.acquire = MagicMock(return_value=conn)
    return pool, pool  # second element is pool itself (for attribute inspection)


@pytest.mark.asyncio
async def test_is_processed_returns_true_when_row_exists():
    pool, _ = _make_pool(fetch_one_result={"id": 1})
    assert await db.is_processed(pool, "vera", "msg001") is True


@pytest.mark.asyncio
async def test_is_processed_returns_false_when_no_row():
    pool, _ = _make_pool(fetch_one_result=None)
    assert await db.is_processed(pool, "vera", "msg001") is False


@pytest.mark.asyncio
async def test_mark_processed_inserts_row():
    pool, _ = _make_pool()
    await db.mark_processed(pool, "vera", "msg001")
    pool.execute.assert_awaited_once()
    sql, *args = pool.execute.call_args.args
    assert "INSERT" in sql.upper()
    assert "vera" in args
    assert "msg001" in args


@pytest.mark.asyncio
async def test_mark_processed_uses_on_conflict_do_nothing():
    pool, _ = _make_pool()
    await db.mark_processed(pool, "vera", "msg001")
    sql = pool.execute.call_args.args[0]
    assert "conflict" in sql.lower()


@pytest.mark.asyncio
async def test_get_chat_language_returns_stored_value():
    pool, _ = _make_pool(fetch_one_result={"language": "ru"})
    assert await db.get_chat_language(pool, -1001) == "ru"


@pytest.mark.asyncio
async def test_get_chat_language_returns_default_when_not_set():
    pool, _ = _make_pool(fetch_one_result=None)
    assert await db.get_chat_language(pool, -1001) == "ru"


@pytest.mark.asyncio
async def test_set_chat_language_upserts():
    pool, _ = _make_pool()
    await db.set_chat_language(pool, -1001, "en")
    pool.execute.assert_awaited_once()
    sql, *args = pool.execute.call_args.args
    assert "INSERT" in sql.upper() or "UPDATE" in sql.upper()
    assert -1001 in args
    assert "en" in args


@pytest.mark.asyncio
async def test_ensure_chat_language_sets_from_tg_code_when_absent():
    pool, _ = _make_pool(fetch_one_result=None)
    await db.ensure_chat_language(pool, -1001, "ru-RU")
    pool.execute.assert_awaited()


@pytest.mark.asyncio
async def test_ensure_chat_language_uses_ru_fallback_for_unsupported():
    pool, _ = _make_pool(fetch_one_result=None)
    await db.ensure_chat_language(pool, -1001, "de")
    sql, *args = pool.execute.call_args.args
    assert "ru" in args


@pytest.mark.asyncio
async def test_ensure_chat_language_does_not_overwrite_existing():
    pool, _ = _make_pool(fetch_one_result={"language": "en"})
    await db.ensure_chat_language(pool, -1001, "ru")
    pool.execute.assert_not_awaited()

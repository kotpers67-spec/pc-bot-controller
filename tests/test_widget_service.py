import pytest
from aiohttp import web
from src.services.widget_service import (
    render_ascii_bar,
    build_compact_widget_text,
    get_widget_keyboard,
    stop_auto_refresh,
    is_auto_refresh_running,
    get_official_widget_html,
    get_widget_chat_data,
)
from src.services.webapp_server import WebAppServer


def test_render_ascii_bar():
    assert render_ascii_bar(0, 10) == "░░░░░░░░░░"
    assert render_ascii_bar(50, 10) == "█████░░░░░"
    assert render_ascii_bar(100, 10) == "██████████"
    assert render_ascii_bar(-10, 10) == "░░░░░░░░░░"
    assert render_ascii_bar(120, 10) == "██████████"


@pytest.mark.asyncio
async def test_build_compact_widget_text():
    text = await build_compact_widget_text()
    assert "СИСТЕМНЫЙ ИНТЕРАКТИВНЫЙ ПУЛЬТ" in text
    assert "CPU:" in text
    assert "RAM:" in text
    assert "DISK:" in text
    assert "Antigravity:" in text


def test_get_widget_keyboard_without_webapp():
    kb = get_widget_keyboard(auto_refresh_active=False)
    callbacks = [btn.callback_data for row in kb.inline_keyboard for btn in row if btn.callback_data]
    assert "widget_refresh" in callbacks
    assert "widget_toggle_auto" in callbacks
    assert "widget_screenshot" in callbacks
    assert "acc:list:" in callbacks
    assert "menu_main" in callbacks

    # Check button text when inactive
    auto_btn = [btn for row in kb.inline_keyboard for btn in row if btn.callback_data == "widget_toggle_auto"][0]
    assert "ВКЛ" in auto_btn.text


def test_get_widget_keyboard_with_webapp():
    kb = get_widget_keyboard(auto_refresh_active=True, webapp_url="https://example.com/app")
    webapp_btns = [btn for row in kb.inline_keyboard for btn in row if btn.web_app]
    assert len(webapp_btns) == 1
    assert webapp_btns[0].web_app.url == "https://example.com/app"

    # Check button text when active
    auto_btn = [btn for row in kb.inline_keyboard for btn in row if btn.callback_data == "widget_toggle_auto"][0]
    assert "СТОП" in auto_btn.text


def test_official_widget_html_spec():
    import zlib
    html = get_official_widget_html()
    assert len(html.encode("utf-8")) <= 32768
    compressed = zlib.compress(html.encode("utf-8"), level=9)
    assert len(compressed) <= 4096
    assert "TelegramWidget" in html
    assert "--tg-theme-" in html
    assert "safe-area-inset-bottom" in html


@pytest.mark.asyncio
async def test_widget_chat_data():
    import json
    data_str = await get_widget_chat_data()
    assert len(data_str.encode("utf-8")) <= 1024
    parsed = json.loads(data_str)
    assert "cpu" in parsed
    assert "ram" in parsed
    assert "status" in parsed


@pytest.mark.asyncio
async def test_webapp_server_endpoints():
    import aiohttp
    server = WebAppServer(port=8099)
    await server.start()
    try:
        async with aiohttp.ClientSession() as session:
            # 1. Index / Dashboard
            async with session.get("http://127.0.0.1:8099/") as resp:
                assert resp.status == 200
                html = await resp.text()
                assert "Antigravity" in html

            # 2. Status API
            async with session.get("http://127.0.0.1:8099/api/status") as resp:
                assert resp.status == 200
                data = await resp.json()
                assert data["status"] == "ok"
                assert "cpu" in data
                assert "ram" in data
                assert "antigravity" in data

            # 3. Action API
            async with session.post("http://127.0.0.1:8099/api/action", json={"action": "test_ping"}) as resp:
                assert resp.status == 200
                res_data = await resp.json()
                assert res_data["success"] is True
    finally:
        await server.stop()

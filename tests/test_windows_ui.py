"""Offline tests for the Windows desktop UI, cursor companion, worker filters, and Gemini STT cleanup."""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
import sys
from unittest.mock import patch

import httpx
import pytest

from freefall.act import interrupt as act_interrupt
from freefall.audio import stt

ROOT = Path(__file__).resolve().parents[1]
UI_DIR = ROOT / "clients" / "windows" / "ui"


def _load_ui_module(name: str):
    path = UI_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"freefall_win_ui_{name}", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_drop_orb_renderer_all_states():
    companion = _load_ui_module("cursor_companion")
    app_mod = _load_ui_module("app")
    theme = app_mod.THEMES["dark"]
    for state in ("idle", "listening", "thinking", "working", "paused", "error", "done"):
        img = companion.render_drop_orb_pil(48, state, theme, with_glow=True, ss=2)
        assert img.mode == "RGBA"
        assert img.size == (48, 48)


def test_buddy_flight_progress_and_trail():
    companion = _load_ui_module("cursor_companion")
    flight = companion.BuddyFlight.plan(100.0, 100.0, 420.0, 260.0, now=10.0, scale=1.0)
    assert flight.progress(10.0) == 0.0
    assert flight.finished(10.0) is False
    assert flight.finished(12.5) is True
    pos, tilt, scale_mult = flight.pose(10.25)
    assert len(pos) == 2
    assert isinstance(tilt, float)
    assert scale_mult >= 1.0
    trail = flight.trail(10.25)
    assert len(trail) > 0
    assert all(len(pt) == 4 for pt in trail)


def test_worker_jitter_and_esc_filter(monkeypatch):
    worker = _load_ui_module("worker")

    monkeypatch.setattr(worker, "_cursor_pos", lambda: (505, 505))
    monkeypatch.setitem(worker._state, "brain", None)
    monkeypatch.setitem(worker._state, "started_at", 100.0)
    monkeypatch.setitem(worker._state, "last_cursor", (500, 500))

    # Esc kill switch must never be suppressed during grace window or jitter.
    assert worker._should_ignore_input("key_down", act_interrupt.ESC_KEYCODE, 100.2) is False
    # Mouse move inside the 1.8 s startup grace window is ignored.
    assert worker._should_ignore_input("mouse_move", None, 100.5) is True
    # After grace window, small move (< 18 px) is ignored; larger move (> 18 px) passes.
    assert worker._should_ignore_input("mouse_move", None, 103.0) is True
    monkeypatch.setattr(worker, "_cursor_pos", lambda: (550, 550))
    assert worker._should_ignore_input("mouse_move", None, 103.1) is False


def test_live_confirmation_prompts_once_per_session(monkeypatch):
    app_mod = _load_ui_module("app")

    class DummyVar:
        def __init__(self, value):
            self.value = value

        def get(self):
            return self.value

        def set(self, value):
            self.value = value

    class DummyApp:
        def __init__(self):
            self.running = False
            self.voice_waiting = False
            self.live_confirmed = False
            self.mode_var = DummyVar("live")
            self.minimize_live_var = DummyVar(True)
            self.prefs = {"mode": "live"}
            self.launched = []

        def _get_prompt_text(self):
            return "open notepad"

        def _refresh_mode_ui(self):
            pass

        def _launch_worker(self, args, **kwargs):
            self.launched.append((args, kwargs))

    DummyApp._ensure_live_confirmed = app_mod.FreefallApp._ensure_live_confirmed
    DummyApp._select_mode = app_mod.FreefallApp._select_mode
    DummyApp._run_text_task = app_mod.FreefallApp._run_text_task
    DummyApp._run_voice_task = app_mod.FreefallApp._run_voice_task

    calls = []
    answers = iter([False, True, True])
    monkeypatch.setattr(app_mod.messagebox, "askyesno", lambda *a, **k: (calls.append(a), next(answers))[1])
    monkeypatch.setattr(app_mod, "_save_ui_prefs", lambda _p: None)

    dummy = DummyApp()
    dummy._run_voice_task()
    assert len(calls) == 1 and dummy.live_confirmed is False and len(dummy.launched) == 0

    dummy._run_voice_task()
    dummy._run_voice_task()
    dummy._run_text_task()
    assert len(calls) == 2 and dummy.live_confirmed is True and len(dummy.launched) == 3

    dummy._select_mode("dry-run")
    assert dummy.live_confirmed is False
    dummy._select_mode("live")
    dummy._run_voice_task()
    assert len(calls) == 3 and len(dummy.launched) == 4


@pytest.mark.parametrize(("raw", "expected"), [("00:00:00", ""), ("0:02", ""), ("open notepad", "open notepad")])
def test_gemini_stt_drops_timestamp_only_silence(raw, expected):
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": raw}]}}]})

    mock_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        with patch.object(stt, "client", return_value=mock_client):
            g = stt.GeminiTranscription("gemini-3.1-flash-lite", "fake-key", "https://example.invalid")
            out = asyncio.run(g.transcribe(b"\x00\x00" * 1600, 16000))
            assert out == expected
    finally:
        asyncio.run(mock_client.aclose())

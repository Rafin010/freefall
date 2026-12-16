"""Stdio bridge around `freefall.cli` for the Windows desktop UI and cursor companion.

Emits structured events over stdout for confirmation prompts, microphone metering,
and cursor target telemetry while filtering sub-threshold Windows cursor jitter
during the startup grace window and confirmation clicks.
"""

from __future__ import annotations

import asyncio
import ctypes
from ctypes import wintypes
import json
import math
import os
import sys
import threading
import time
from typing import Any

import freefall.act.interrupt as act_interrupt
import freefall.act.windows as act_windows
import freefall.audio as audio_pkg
import freefall.audio.sources as audio_sources
from freefall.audio.vad import rms_dbfs
import freefall.cli as cli
import freefall.safety as safety
import freefall.safety.gate as safety_gate
import freefall.safety.killswitch as safety_killswitch

CONFIRM_PREFIX = "__FREEFALL_UI_CONFIRM__:"
MIC_PREFIX = "__FREEFALL_UI_MIC__:"
POS_PREFIX = "__FREEFALL_UI_POS__:"

_MOVE_THRESHOLD_PX = 18.0
_STARTUP_GRACE_S = 1.8

_state: dict[str, Any] = {
    "killswitch": None,
    "brain": None,
    "loop": None,
    "started_at": 0.0,
    "confirm_future": None,
    "confirm_loop": None,
    "last_cursor": None,
}
_lock = threading.Lock()


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except Exception:
            pass


def _cursor_pos() -> tuple[int, int] | None:
    if sys.platform != "win32":
        return None
    try:
        pt = wintypes.POINT()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    except Exception:
        pass
    return None


class TrackedKillSwitch(safety_killswitch.KillSwitch):
    """Tracks the active session KillSwitch so the UI Stop button triggers it cleanly."""

    def __init__(self, window_s: float = 1.0):
        super().__init__(window_s=window_s)
        with _lock:
            _state["killswitch"] = self


def _resolve_confirm(allowed: bool) -> None:
    with _lock:
        fut = _state.get("confirm_future")
        loop = _state.get("confirm_loop")
        _state["confirm_future"] = None
        _state["confirm_loop"] = None
    if fut is not None and loop is not None and not fut.done():
        try:
            loop.call_soon_threadsafe(lambda: fut.set_result(allowed) if not fut.done() else None)
        except RuntimeError:
            pass


def _trigger_stop() -> None:
    _resolve_confirm(False)
    with _lock:
        ks = _state.get("killswitch")
        brain = _state.get("brain")
        loop = _state.get("loop")
    if ks is not None:
        ks.trigger("Stopped from Freefall Windows UI")
    if loop is not None and brain is not None:

        def _stop_async() -> None:
            brain.interrupt("UI Stop")
            vt = getattr(brain, "_voice_task", None)
            if vt is not None and not vt.done():
                vt.cancel()

        try:
            loop.call_soon_threadsafe(_stop_async)
        except RuntimeError:
            pass


def _stdin_reader() -> None:
    try:
        for raw in sys.stdin:
            cmd = raw.strip()
            if not cmd:
                continue
            if cmd == "__STOP__":
                _trigger_stop()
            elif cmd == "__CONFIRM_ALLOW__":
                _resolve_confirm(True)
            elif cmd == "__CONFIRM_DENY__":
                _resolve_confirm(False)
    except Exception:
        pass
    finally:
        _resolve_confirm(False)


async def gui_confirm(cmd, verdict) -> bool:
    """Emit a confirmation request to the desktop UI and await Allow/Deny (60s timeout)."""
    loop = asyncio.get_running_loop()
    fut: asyncio.Future[bool] = loop.create_future()
    with _lock:
        _state["confirm_future"] = fut
        _state["confirm_loop"] = loop
        _state["last_cursor"] = _cursor_pos()
    payload = {
        "action": safety_gate.describe_command(cmd),
        "raw": cmd.raw,
        "reason": verdict.reason,
    }
    print(CONFIRM_PREFIX + json.dumps(payload, ensure_ascii=False), flush=True)
    try:
        async with asyncio.timeout(60):
            return await fut
    except Exception:
        return False
    finally:
        with _lock:
            if _state.get("confirm_future") is fut:
                _state["confirm_future"] = None
                _state["confirm_loop"] = None
            _state["last_cursor"] = _cursor_pos()


_orig_handle = act_interrupt.UserInputMonitor.handle


def _should_ignore_input(kind: str, keycode: int | None, now: float) -> bool:
    """Filter tiny Windows mouse-move jitter during startup, voice listening, and confirm clicks."""
    if kind == "key_down" and keycode == act_interrupt.ESC_KEYCODE:
        return False  # Esc x2 kill switch must always pass immediately
    with _lock:
        brain = _state.get("brain")
        started_at = _state.get("started_at", 0.0)
        last_pos = _state.get("last_cursor")

    if brain is not None:
        if getattr(brain, "_answering", False):
            return True
        answered_t = getattr(brain, "_answered_t", 0.0) or 0.0
        if answered_t > 0.0 and 0.0 <= now - answered_t < 0.65:
            return True
        vt = getattr(brain, "_voice_task", None)
        if vt is not None and not vt.done() and not getattr(brain, "task", ""):
            if kind == "mouse_move":
                return True

    if kind == "mouse_move":
        if started_at > 0.0 and (now - started_at) < _STARTUP_GRACE_S:
            pos = _cursor_pos()
            if pos is not None:
                with _lock:
                    _state["last_cursor"] = pos
            return True
        pos = _cursor_pos()
        if pos is not None:
            if last_pos is None:
                with _lock:
                    _state["last_cursor"] = pos
                return True
            dist = math.hypot(pos[0] - last_pos[0], pos[1] - last_pos[1])
            if dist < _MOVE_THRESHOLD_PX:
                return True
            with _lock:
                _state["last_cursor"] = pos
    return False


def gui_monitor_handle(self, kind: str, keycode: int | None, tagged: bool, now: float | None = None) -> None:
    """Drop synthetic self-events and ignored Windows jitter before forwarding to UserInputMonitor."""
    if tagged:
        return
    t = time.monotonic() if now is None else now
    if _should_ignore_input(kind, keycode, t):
        return
    _orig_handle(self, kind, keycode, tagged, t)


_orig_watch = cli.watch_user_input


def gui_watch_user_input(brain, executor, loop):
    """Record session brain/loop references before starting the OS input hook monitor."""
    with _lock:
        _state["brain"] = brain
        _state["loop"] = loop
        _state["started_at"] = time.monotonic()
        _state["last_cursor"] = _cursor_pos()
    return _orig_watch(brain, executor, loop)


def _apply_mic_device() -> None:
    dev = os.environ.get("FREEFALL_UI_MIC_DEVICE", "").strip()
    if not dev:
        return
    try:
        import sounddevice as sd

        idx = int(dev)
        out_dev = sd.default.device[1] if isinstance(sd.default.device, (list, tuple)) else None
        sd.default.device = (idx, out_dev)
    except Exception:
        pass


_orig_mic_chunks = audio_sources.mic_chunks


async def _metered_mic_chunks(rate: int = 16000, chunk_ms: int = audio_sources.CHUNK_MS):
    last_emit = 0.0
    async for pcm, sr in _orig_mic_chunks(rate=rate, chunk_ms=chunk_ms):
        now = time.monotonic()
        if now - last_emit >= 0.065:
            last_emit = now
            db = rms_dbfs(pcm)
            lv = max(0.0, min(1.0, (db + 55.0) / 40.0))
            print(f"{MIC_PREFIX}{lv:.3f}", flush=True)
        yield pcm, sr


_orig_win_post = act_windows.WindowsBackend.post


def _tracked_win_post(self, e):
    if getattr(e, "kind", None) in {"mouse_move", "mouse_drag", "mouse_down"}:
        x = getattr(e, "x", None)
        y = getattr(e, "y", None)
        if x is not None and y is not None:
            print(
                POS_PREFIX + json.dumps({"x": float(x), "y": float(y), "ripple": e.kind == "mouse_down"}),
                flush=True,
            )
    return _orig_win_post(self, e)


def main() -> int:
    """Install UI hooks and delegate execution to `freefall.cli.main`."""
    _configure_stdio()
    _apply_mic_device()
    safety_killswitch.KillSwitch = TrackedKillSwitch
    safety.KillSwitch = TrackedKillSwitch
    safety.terminal_confirm = gui_confirm
    safety_gate.terminal_confirm = gui_confirm
    act_interrupt.UserInputMonitor.handle = gui_monitor_handle
    cli.watch_user_input = gui_watch_user_input
    audio_sources.mic_chunks = _metered_mic_chunks
    audio_pkg.mic_chunks = _metered_mic_chunks
    act_windows.WindowsBackend.post = _tracked_win_post

    reader = threading.Thread(target=_stdin_reader, name="freefall-ui-stdin", daemon=True)
    reader.start()
    return cli.main(sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())

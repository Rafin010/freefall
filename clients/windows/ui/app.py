"""Freefall for Windows — Custom Desktop UI inspired by github.com/walidboulanouar/freefall.

Visual design tokens, Drop-Orb geometry, popover card structure, companion states,
and confirmation pill follow `app/Sources/FreefallClient/UI/Theme.swift`,
`BuddyViews.swift`, and `PopoverView.swift`, adapted natively for Windows 11.
"""

from __future__ import annotations

import ast
import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
import tomllib
import traceback

if sys.platform == "win32":
    import winreg
else:
    winreg = None  # type: ignore[assignment]

from PIL import Image, ImageDraw, ImageTk

BASE_DIR = Path(__file__).resolve().parent
REPO_DIR = BASE_DIR.parents[2]
try:
    from .cursor_companion import CursorBuddyController, render_drop_orb_pil
except ImportError:
    if str(BASE_DIR) not in sys.path:
        sys.path.insert(0, str(BASE_DIR))
    from cursor_companion import CursorBuddyController, render_drop_orb_pil

WORKER_PATH = BASE_DIR / "worker.py"
RUNS_DIR = REPO_DIR / "runs"
CONFIG_DIR = Path.home() / ".config" / "freefall"
ICON_PATH = CONFIG_DIR / "freefall.ico"
CONFIG_PATH = CONFIG_DIR / "config.toml"
UI_PREFS_PATH = CONFIG_DIR / "windows_ui.json"
ERROR_LOG_PATH = CONFIG_DIR / "ui_error.log"

CONFIRM_PREFIX = "__FREEFALL_UI_CONFIRM__:"
MIC_PREFIX = "__FREEFALL_UI_MIC__:"
POS_PREFIX = "__FREEFALL_UI_POS__:"


def _resolve_python() -> Path:
    """Prefer the repository venv Python when present, otherwise fall back to sys.executable."""
    for candidate in (
        REPO_DIR / ".venv" / "Scripts" / "python.exe",
        REPO_DIR / ".venv" / "bin" / "python",
    ):
        if candidate.exists():
            return candidate
    return Path(sys.executable)


# Global hotkey: Ctrl + Shift + Space
HOTKEY_ID = 0x4646
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
VK_SPACE = 0x20
WM_HOTKEY = 0x0312

PROVIDER_PRESETS = [
    "gemini:gemini-3.1-flash-lite",
    "openrouter:google/gemini-3.1-flash-lite",
    "openai:gpt-6-luna",
    "anthropic:claude-haiku-5-5",
    "deepseek:deepseek-flash",
    "ollama:qwen2.5vl",
    "lmstudio:qwen2.5vl",
    "fake:demo",
]

DECIDER_PRESETS = [
    "local",
    "structured:gemini:gemini-3.1-flash-lite",
    "openai:gpt-6-luna",
]

STT_PRESETS = [
    "gemini:gemini-3.1-flash-lite",
    "openai:gpt-4o-mini-transcribe",
    "whisper-local",
    "deepseek:asr",
]

API_KEY_VARS = [
    ("GEMINI_API_KEY", "Google Gemini"),
    ("OPENROUTER_API_KEY", "OpenRouter"),
    ("OPENAI_API_KEY", "OpenAI"),
    ("ANTHROPIC_API_KEY", "Anthropic"),
    ("DEEPSEEK_API_KEY", "DeepSeek"),
]

# Design Tokens directly from app/Sources/FreefallClient/UI/Theme.swift
THEMES = {
    "dark": {
        "surface": "#1D1F26",
        "sunken": "#15171C",
        "card": "#232630",
        "segment_bg": "#15171C",
        "segment_active": "#2B2F3B",
        "hairline": "#2D313C",
        "hairline_strong": "#3C4252",
        "ink": "#F3F4F7",
        "ink2": "#A4A9B5",
        "ink3": "#6D7380",
        "canopy": "#FF7246",
        "canopy_hi": "#FF9C73",
        "canopy_deep": "#F0582B",
        "canopy_soft": "#342220",
        "hold": "#FFBB2E",
        "hold_deep": "#E8A010",
        "cutaway": "#FF5577",
        "landed": "#38C98B",
        "sky": "#7EAFFF",
        "pill_bg": "#1A1C22",
        "pill_btn": "#282C36",
        "pill_hover": "#343946",
        "keycap": "#232630",
        "dwm_dark": 1,
    },
    "light": {
        "surface": "#FFFFFF",
        "sunken": "#F2F3F5",
        "card": "#F8F9FB",
        "segment_bg": "#ECEEF2",
        "segment_active": "#FFFFFF",
        "hairline": "#E2E4E9",
        "hairline_strong": "#CDD1DA",
        "ink": "#15171C",
        "ink2": "#5A606C",
        "ink3": "#8C919C",
        "canopy": "#FF6233",
        "canopy_hi": "#FF8F61",
        "canopy_deep": "#E34A1C",
        "canopy_soft": "#FDECE6",
        "hold": "#F2A600",
        "hold_deep": "#D48A00",
        "cutaway": "#E3365A",
        "landed": "#1FA971",
        "sky": "#5E9BFF",
        "pill_bg": "#F7F8FA",
        "pill_btn": "#E6E8EE",
        "pill_hover": "#D8DBE4",
        "keycap": "#ECEEF2",
        "dwm_dark": 0,
    },
}

MODE_META = {
    "dry-run": ("Dry-run", "Plans every click and key on your real screen. Posts nothing."),
    "live": ("Live", "Controls mouse & keyboard. Minimizes while acting; Esc x2 stops."),
    "demo": ("Demo", "Scripted offline preview: no API key or network needed."),
}


def _hex_to_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _hex_to_colorref(h: str) -> int:
    r, g, b = _hex_to_rgb(h)
    return (b << 16) | (g << 8) | r


def _rgba(h: str, alpha: int = 255) -> tuple[int, int, int, int]:
    r, g, b = _hex_to_rgb(h)
    return r, g, b, alpha


def _enable_dpi_awareness() -> None:
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Freefall.Windows.Desktop")
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _apply_dwm_style(window: tk.Misc, theme: dict, *, rounded: bool = True, border_hex: str | None = None) -> None:
    if sys.platform != "win32":
        return
    try:
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id()) or window.winfo_id()
        dwm = ctypes.windll.dwmapi
        dark_val = ctypes.c_int(int(theme["dwm_dark"]))
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_val), 4)
        if rounded:
            round_val = ctypes.c_int(2)
            dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(round_val), 4)
        cap_val = ctypes.c_int(_hex_to_colorref(theme["surface"]))
        dwm.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(cap_val), 4)
        txt_val = ctypes.c_int(_hex_to_colorref(theme["ink"]))
        dwm.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(txt_val), 4)
        b_col = border_hex or theme["hairline_strong"]
        brd_val = ctypes.c_int(_hex_to_colorref(b_col))
        dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(brd_val), 4)
    except Exception:
        pass


def _read_user_env(name: str) -> str | None:
    if winreg is None:
        return os.environ.get(name) or None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, name)
            return str(val) if val else None
    except OSError:
        return None


def _write_user_env(name: str, value: str) -> None:
    if winreg is not None:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment", 0, winreg.KEY_SET_VALUE) as key:
            if value:
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
            else:
                try:
                    winreg.DeleteValue(key, name)
                except FileNotFoundError:
                    pass
    if value:
        os.environ[name] = value
    else:
        os.environ.pop(name, None)
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 2000, None)
        except Exception:
            pass


def _sync_user_env() -> None:
    for env_name, _ in API_KEY_VARS:
        if not os.environ.get(env_name):
            val = _read_user_env(env_name)
            if val:
                os.environ[env_name] = val


def _load_user_config() -> dict:
    if not CONFIG_PATH.exists():
        return {
            "provider": "gemini:gemini-3.1-flash-lite",
            "decider": "local",
            "stt": "gemini:gemini-3.1-flash-lite",
            "max_turns": 0,
        }
    try:
        with CONFIG_PATH.open("rb") as fh:
            data = tomllib.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _toml_value(val) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        return repr(val)
    if isinstance(val, list):
        return "[" + ", ".join(_toml_value(x) for x in val) + "]"
    s = str(val).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{s}"'


def _save_user_config(updates: dict) -> None:
    data = _load_user_config()
    data.update(updates)
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"{k} = {_toml_value(v)}" for k, v in data.items() if not isinstance(v, dict)]
    for k, v in data.items():
        if isinstance(v, dict):
            lines.append(f"\n[{k}]")
            for sk, sv in v.items():
                lines.append(f"{sk} = {_toml_value(sv)}")
    CONFIG_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _load_ui_prefs() -> dict:
    try:
        if UI_PREFS_PATH.exists():
            return json.loads(UI_PREFS_PATH.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {"theme": "dark", "mode": "dry-run", "minimize_live": True, "companion": True, "mic_device": ""}


def _save_ui_prefs(prefs: dict) -> None:
    try:
        UI_PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
        UI_PREFS_PATH.write_text(json.dumps(prefs, indent=2), encoding="utf-8")
    except Exception:
        pass


def _list_input_mics() -> list[tuple[str, str]]:
    """Return [(id_str, label)] of usable Windows input microphones."""
    items: list[tuple[str, str]] = [("", "System Default")]
    try:
        import sounddevice as sd

        apis = sd.query_hostapis()
        seen_names: set[str] = set()
        for idx, dev in enumerate(sd.query_devices()):
            if int(dev.get("max_input_channels", 0)) <= 0:
                continue
            api_name = str(apis[dev["hostapi"]]["name"]) if dev.get("hostapi") is not None else ""
            if "WDM-KS" in api_name:
                continue
            name = str(dev.get("name", f"Device {idx}")).strip()
            if name in seen_names or "Sound Mapper" in name or "Primary Sound" in name:
                continue
            seen_names.add(name)
            items.append((str(idx), name))
    except Exception:
        pass
    return items


def _required_key_for_provider(provider: str) -> str | None:
    vendor = provider.split(":", 1)[0].strip().lower()
    return {
        "gemini": "GEMINI_API_KEY",
        "google": "GEMINI_API_KEY",
        "gemini-live": "GEMINI_API_KEY",
        "gemini-computer-use": "GEMINI_API_KEY",
        "openrouter": "OPENROUTER_API_KEY",
        "openai": "OPENAI_API_KEY",
        "openai-responses": "OPENAI_API_KEY",
        "openai-realtime": "OPENAI_API_KEY",
        "anthropic": "ANTHROPIC_API_KEY",
        "claude": "ANTHROPIC_API_KEY",
        "deepseek": "DEEPSEEK_API_KEY",
        "vercel": "AI_GATEWAY_API_KEY",
    }.get(vendor)


def _extract_quoted_text(raw: str) -> str:
    try:
        val = ast.literal_eval(raw)
        if isinstance(val, str):
            return val
    except Exception:
        pass
    return raw.strip('"')


def _humanize_command(raw_cmd: str) -> tuple[str, bool]:
    """Convert raw Freefall command lines into human-friendly step titles."""
    raw = raw_cmd.strip()
    parts = raw.split(None, 1)
    verb = parts[0].lower() if parts else ""
    rest = parts[1].strip() if len(parts) > 1 else ""

    if verb == "click":
        toks = rest.split()
        coords = f"({toks[0]}, {toks[1]})" if len(toks) >= 2 else rest
        return f"Clicked {coords}", False
    if verb == "double":
        toks = rest.split()
        coords = f"({toks[0]}, {toks[1]})" if len(toks) >= 2 else rest
        return f"Double-clicked {coords}", False
    if verb == "move":
        toks = rest.split()
        coords = f"({toks[0]}, {toks[1]})" if len(toks) >= 2 else rest
        return f"Moved pointer to {coords}", False
    if verb == "drag":
        return "Dragged across screen", False
    if verb == "scroll":
        return "Scrolled view", False
    if verb == "type":
        txt = _extract_quoted_text(rest)
        short = txt if len(txt) <= 30 else txt[:27] + "..."
        return f'Typed "{short}"', False
    if verb == "press":
        return f"Pressed {rest}", False
    if verb == "hold":
        return f"Held {rest}", False
    if verb == "release":
        return f"Released {rest}", False
    if verb == "wait":
        return f"Waited {rest} ms", False
    if verb == "open":
        tgt = _extract_quoted_text(rest)
        return f'Opened "{tgt}"', False
    if verb == "answer":
        return "Answered question", True
    if verb == "say":
        return "Spoke reply", True
    if verb == "done":
        summary = _extract_quoted_text(rest)
        short = summary if len(summary) <= 38 else summary[:35] + "..."
        return (short or "Finished task"), True
    if verb == "inspect":
        return "Inspected screen area", False
    return (raw if len(raw) <= 42 else raw[:39] + "..."), False


class DropOrbRenderer:
    """Thin cached Tk adapter around the shared 8x studio-grade Drop-Orb renderer."""

    def __init__(self) -> None:
        self._cache: dict[tuple, ImageTk.PhotoImage] = {}

    def render(self, size: int, state: str, theme: dict, bg_hex: str, phase: float = 0.0) -> ImageTk.PhotoImage:
        q_phase = round(phase * 12) % 12 if state in {"listening", "thinking"} else 0
        key = (size, state, theme["surface"], bg_hex, q_phase)
        if key in self._cache:
            return self._cache[key]
        out = render_drop_orb_pil(
            size,
            state,
            theme,
            shimmer_phase=q_phase / 12.0,
            bg_rgba=_rgba(bg_hex, 255),
            with_glow=False,
            ss=8,
        )
        photo = ImageTk.PhotoImage(out)
        if len(self._cache) > 160:
            self._cache.clear()
        self._cache[key] = photo
        return photo

    def ensure_ico(self, force: bool = False) -> ImageTk.PhotoImage:
        """Generate multi-size HD freefall.ico and return a 64px PhotoImage for iconphoto."""
        t = THEMES["dark"]
        if force or not ICON_PATH.exists():
            ICON_PATH.parent.mkdir(parents=True, exist_ok=True)
            # Build crisp multi-resolution ICO with 8x supersampling per icon frame
            base = render_drop_orb_pil(256, "idle", t, bg_rgba=(0, 0, 0, 0), with_glow=False, ss=4)
            base.save(
                ICON_PATH,
                format="ICO",
                sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
            )
        img64 = render_drop_orb_pil(64, "idle", t, bg_rgba=(0, 0, 0, 0), with_glow=False, ss=6)
        return ImageTk.PhotoImage(img64)


class IconRenderer:
    """Crisp 4x supersampled vector icons for the header and buttons."""

    def __init__(self) -> None:
        self._cache: dict[tuple, ImageTk.PhotoImage] = {}

    def render(self, kind: str, size: int, fg_hex: str, bg_hex: str) -> ImageTk.PhotoImage:
        key = (kind, size, fg_hex, bg_hex)
        if key in self._cache:
            return self._cache[key]

        ss = 4
        box = size * ss
        img = Image.new("RGBA", (box, box), _rgba(bg_hex, 255))
        d = ImageDraw.Draw(img, "RGBA")
        fg = _rgba(fg_hex, 255)
        cx = cy = box / 2.0

        if kind == "gear":
            r_outer = box * 0.40
            r_inner = box * 0.28
            r_hole = box * 0.13
            for i in range(8):
                ang = i * (math.pi / 4.0)
                tx = cx + math.cos(ang) * (r_outer - ss)
                ty = cy + math.sin(ang) * (r_outer - ss)
                rad = box * 0.09
                d.ellipse((tx - rad, ty - rad, tx + rad, ty + rad), fill=fg)
            d.ellipse((cx - r_inner, cy - r_inner, cx + r_inner, cy + r_inner), fill=fg)
            d.ellipse((cx - r_hole, cy - r_hole, cx + r_hole, cy + r_hole), fill=_rgba(bg_hex, 255))
        elif kind == "moon":
            r = box * 0.34
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fg)
            ox, oy = cx + box * 0.13, cy - box * 0.11
            r2 = box * 0.28
            d.ellipse((ox - r2, oy - r2, ox + r2, oy + r2), fill=_rgba(bg_hex, 255))
        elif kind == "sun":
            r = box * 0.19
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fg)
            for i in range(8):
                ang = i * (math.pi / 4.0)
                x0 = cx + math.cos(ang) * (box * 0.26)
                y0 = cy + math.sin(ang) * (box * 0.26)
                x1 = cx + math.cos(ang) * (box * 0.38)
                y1 = cy + math.sin(ang) * (box * 0.38)
                d.line([(x0, y0), (x1, y1)], fill=fg, width=max(2, int(1.6 * ss)))
        elif kind == "mic_ring":
            # Circular outlined or solid mic icon
            stroke = max(2, int(1.5 * ss))
            d.ellipse((2 * ss, 2 * ss, box - 2 * ss, box - 2 * ss), outline=fg, width=stroke)
            mw = box * 0.11
            d.rounded_rectangle((cx - mw, cy - box * 0.20, cx + mw, cy + box * 0.04), radius=mw, fill=fg)
            d.arc(
                (cx - box * 0.19, cy - box * 0.08, cx + box * 0.19, cy + box * 0.17),
                start=0,
                end=180,
                fill=fg,
                width=stroke,
            )
            d.line([(cx, cy + box * 0.17), (cx, cy + box * 0.26)], fill=fg, width=stroke)
            d.line([(cx - box * 0.10, cy + box * 0.26), (cx + box * 0.10, cy + box * 0.26)], fill=fg, width=stroke)
        elif kind == "mic_solid":
            d.ellipse((1 * ss, 1 * ss, box - 1 * ss, box - 1 * ss), fill=fg)
            wht = (255, 255, 255, 255)
            stroke = max(2, int(1.5 * ss))
            mw = box * 0.11
            d.rounded_rectangle((cx - mw, cy - box * 0.20, cx + mw, cy + box * 0.04), radius=mw, fill=wht)
            d.arc(
                (cx - box * 0.19, cy - box * 0.08, cx + box * 0.19, cy + box * 0.17),
                start=0,
                end=180,
                fill=wht,
                width=stroke,
            )
            d.line([(cx, cy + box * 0.17), (cx, cy + box * 0.26)], fill=wht, width=stroke)
            d.line([(cx - box * 0.10, cy + box * 0.26), (cx + box * 0.10, cy + box * 0.26)], fill=wht, width=stroke)

        out = img.resize((size, size), Image.Resampling.LANCZOS)
        photo = ImageTk.PhotoImage(out)
        if len(self._cache) > 120:
            self._cache.clear()
        self._cache[key] = photo
        return photo


class RoundedBox(tk.Canvas):
    """Canvas container with 4x supersampled anti-aliased rounded background & border."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        outer_bg: str,
        fill_bg: str,
        border_color: str,
        radius: int = 12,
        border_width: float = 1.0,
        pad_x: int = 12,
        pad_y: int = 8,
    ) -> None:
        super().__init__(parent, bg=outer_bg, highlightthickness=0, bd=0, height=40)
        self._outer_bg = outer_bg
        self._fill_bg = fill_bg
        self._border_color = border_color
        self._radius = radius
        self._bw = border_width
        self._pad_x = pad_x
        self._pad_y = pad_y
        self._bg_photo: ImageTk.PhotoImage | None = None
        self._last_size = (0, 0)

        self.inner = tk.Frame(self, bg=fill_bg)
        self._win_id = self.create_window(pad_x, pad_y, window=self.inner, anchor="nw")
        self.bind("<Configure>", self._on_canvas_configure)
        self.inner.bind("<Configure>", self._on_inner_configure)

    def set_colors(self, *, outer_bg: str, fill_bg: str, border_color: str, border_width: float | None = None) -> None:
        self._outer_bg = outer_bg
        self._fill_bg = fill_bg
        self._border_color = border_color
        if border_width is not None:
            self._bw = border_width
        self.configure(bg=outer_bg)
        self.inner.configure(bg=fill_bg)
        self._redraw(force=True)

    def _on_inner_configure(self, _e=None) -> None:
        req_h = self.inner.winfo_reqheight() + self._pad_y * 2
        if abs(self.winfo_height() - req_h) > 1:
            self.configure(height=max(24, req_h))

    def _on_canvas_configure(self, event) -> None:
        inner_w = max(1, event.width - self._pad_x * 2)
        self.itemconfigure(self._win_id, width=inner_w)
        self._redraw()

    def _redraw(self, force: bool = False) -> None:
        w = max(self.winfo_width(), self.winfo_reqwidth())
        h = max(self.winfo_height(), self.winfo_reqheight())
        if w <= 2 or h <= 2:
            return
        if not force and self._last_size == (w, h) and self._bg_photo is not None:
            return
        self._last_size = (w, h)

        ss = 4
        img = Image.new("RGBA", (w * ss, h * ss), _rgba(self._outer_bg, 255))
        d = ImageDraw.Draw(img, "RGBA")
        bw_px = max(1, round(self._bw * ss))
        half = bw_px / 2.0
        d.rounded_rectangle(
            (half, half, w * ss - half - 1, h * ss - half - 1),
            radius=self._radius * ss,
            fill=_rgba(self._fill_bg, 255),
            outline=_rgba(self._border_color, 255),
            width=bw_px,
        )
        out = img.resize((w, h), Image.Resampling.LANCZOS)
        self._bg_photo = ImageTk.PhotoImage(out)
        self.delete("bg_rect")
        self.create_image(0, 0, image=self._bg_photo, anchor="nw", tags=("bg_rect",))
        self.tag_lower("bg_rect")


class PillButton(tk.Canvas):
    """Crisp anti-aliased pill button rendered via Pillow."""

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command,
        *,
        outer_bg: str,
        fill_bg: str,
        hover_bg: str,
        fg: str,
        border_color: str = "",
        font: tuple = ("Segoe UI", 9, "bold"),
        pad_x: int = 11,
        pad_y: int = 5,
        radius: int = 999,
        dot_color: str = "",
        stretch: bool = False,
    ) -> None:
        super().__init__(parent, bg=outer_bg, highlightthickness=0, bd=0, cursor="hand2")
        self._text = text
        self._command = command
        self._outer_bg = outer_bg
        self._fill_bg = fill_bg
        self._hover_bg = hover_bg
        self._fg = fg
        self._border_color = border_color
        self._font = font
        self._pad_x = pad_x
        self._pad_y = pad_y
        self._radius = radius
        self._dot_color = dot_color
        self._stretch = stretch
        self._fixed_w: int | None = None
        self._hovered = False
        self._photo: ImageTk.PhotoImage | None = None

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)
        if stretch:
            self.bind("<Configure>", self._on_stretch_cfg)
        self._measure_and_draw()

    def _on_stretch_cfg(self, event) -> None:
        if event.width > 10 and event.width != self._fixed_w:
            self._fixed_w = event.width
            self._measure_and_draw()

    def configure_pill(
        self,
        *,
        text: str | None = None,
        outer_bg: str | None = None,
        fill_bg: str | None = None,
        hover_bg: str | None = None,
        fg: str | None = None,
        border_color: str | None = None,
        dot_color: str | None = None,
        command=None,
    ) -> None:
        if text is not None:
            self._text = text
        if outer_bg is not None:
            self._outer_bg = outer_bg
            self.configure(bg=outer_bg)
        if fill_bg is not None:
            self._fill_bg = fill_bg
        if hover_bg is not None:
            self._hover_bg = hover_bg
        if fg is not None:
            self._fg = fg
        if border_color is not None:
            self._border_color = border_color
        if dot_color is not None:
            self._dot_color = dot_color
        if command is not None:
            self._command = command
        self._measure_and_draw()

    def _measure_and_draw(self) -> None:
        tmp = self.create_text(0, 0, text=self._text, font=self._font, anchor="nw")
        bbox = self.bbox(tmp)
        self.delete(tmp)
        tw = (bbox[2] - bbox[0]) if bbox else 40
        th = (bbox[3] - bbox[1]) if bbox else 16
        dot_space = round(th * 0.85) if self._dot_color else 0
        w = self._fixed_w if (self._stretch and self._fixed_w) else max(28, tw + dot_space + self._pad_x * 2)
        h = max(22, th + self._pad_y * 2)
        if not (self._stretch and self._fixed_w):
            self.configure(width=w, height=h)
        else:
            self.configure(height=h)

        bg_use = self._hover_bg if self._hovered else self._fill_bg
        ss = 4
        img = Image.new("RGBA", (w * ss, h * ss), _rgba(self._outer_bg, 255))
        d = ImageDraw.Draw(img, "RGBA")
        rad = min((h * ss) // 2, self._radius * ss)
        bw = ss if self._border_color else 0
        half = bw / 2.0
        d.rounded_rectangle(
            (half, half, w * ss - half - 1, h * ss - half - 1),
            radius=rad,
            fill=_rgba(bg_use, 255),
            outline=_rgba(self._border_color, 255) if self._border_color else None,
            width=bw,
        )
        out = img.resize((w, h), Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(out)
        self.delete("all")
        self.create_image(0, 0, image=self._photo, anchor="nw")

        if self._dot_color:
            dr = max(3, round(th * 0.22))
            dx = self._pad_x + dr
            dy = h / 2.0
            self.create_oval(dx - dr, dy - dr, dx + dr, dy + dr, fill=self._dot_color, outline="")
            self.create_text(
                dx + dr + round(th * 0.35), dy, text=self._text, fill=self._fg, font=self._font, anchor="w"
            )
        else:
            self.create_text(w / 2.0, h / 2.0, text=self._text, fill=self._fg, font=self._font, anchor="center")

    def _on_enter(self, _e=None) -> None:
        self._hovered = True
        self._measure_and_draw()

    def _on_leave(self, _e=None) -> None:
        self._hovered = False
        self._measure_and_draw()

    def _on_click(self, _e=None) -> None:
        if callable(self._command):
            self._command()


@dataclass
class StepItem:
    id: str
    title: str
    status: str = "active"  # done | active | denied
    started_at: float = field(default_factory=time.monotonic)
    duration_s: float | None = None


@dataclass
class RecentRun:
    task: str
    mode: str
    status: str  # done | stopped | error
    elapsed_s: float
    summary: str = ""


class FreefallApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.scale = max(1.0, float(root.winfo_fpixels("1i")) / 96.0)
        self.prefs = _load_ui_prefs()
        self.theme_name = self.prefs.get("theme", "dark")
        if self.theme_name not in THEMES:
            self.theme_name = "dark"
        self.theme = THEMES[self.theme_name]

        self.orb_renderer = DropOrbRenderer()
        self.icon_renderer = IconRenderer()
        self.app_icon_photo = self.orb_renderer.ensure_ico()
        try:
            self.root.iconphoto(True, self.app_icon_photo)
            self.root.iconbitmap(str(ICON_PATH))
        except Exception:
            pass

        self.buddy = CursorBuddyController(
            self.root,
            self.scale,
            lambda: self.theme,
            on_stop=self.on_companion_stop,
            on_restore=self.restore_from_companion,
        )

        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.proc: subprocess.Popen[str] | None = None
        self.running = False
        self.voice_waiting = False
        self.live_confirmed = False
        self.buddy_state = "idle"
        self.companion_label = ""
        self.last_error_text = ""
        self.anim_phase = 0.0
        self.run_started_at = 0.0
        self.was_hidden_for_run = False
        self.inspector_open = False
        self.ask_focused = False

        self.steps: list[StepItem] = []
        self.recent_runs: list[RecentRun] = []
        self.current_task = ""
        self.current_run_mode = "dry-run"
        self.last_answer_text = ""
        self.raw_logs: list[tuple[str, str | None]] = []

        self.mode_var = tk.StringVar(value=self.prefs.get("mode", "dry-run"))
        if self.mode_var.get() not in MODE_META:
            self.mode_var.set("dry-run")
        self.minimize_live_var = tk.BooleanVar(value=bool(self.prefs.get("minimize_live", True)))
        self.companion_enabled_var = tk.BooleanVar(value=bool(self.prefs.get("companion", True)))

        _sync_user_env()

        self.root.title("Freefall")
        self.root.geometry(f"{self.s(446)}x{self.s(600)}")
        self.root.minsize(self.s(424), self.s(520))
        self.root.resizable(True, True)

        self._build_ui()
        self._apply_theme()
        self._start_global_hotkey()

        self.buddy.set_enabled(bool(self.companion_enabled_var.get()))
        self.buddy.start()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(60, self._poll_events)
        self.root.after(120, self._tick_animation)

    def s(self, px: int) -> int:
        return max(1, round(px * self.scale))

    def _build_ui(self) -> None:
        s = self.s
        t = self.theme

        self.outer = tk.Frame(self.root)
        self.outer.pack(fill=tk.BOTH, expand=True)

        # ── Header ──
        self.hdr = tk.Frame(self.outer, padx=s(16), pady=s(12))
        self.hdr.pack(fill=tk.X)

        self.hdr_right = tk.Frame(self.hdr)
        self.hdr_right.pack(side=tk.RIGHT)

        self.settings_btn = tk.Label(self.hdr_right, bd=0, padx=s(4), pady=s(2), cursor="hand2")
        self.settings_btn.pack(side=tk.RIGHT)
        self.settings_btn.bind("<Button-1>", lambda _e: self._open_settings())

        self.theme_btn = tk.Label(self.hdr_right, bd=0, padx=s(5), pady=s(2), cursor="hand2")
        self.theme_btn.pack(side=tk.RIGHT, padx=(0, s(2)))
        self.theme_btn.bind("<Button-1>", lambda _e: self._toggle_theme())

        self.status_text = tk.Label(self.hdr_right, text="Waiting for you", font=("Segoe UI", 9, "bold"))
        self.status_text.pack(side=tk.RIGHT, padx=(0, s(8)))

        ds = s(9)
        self.status_dot = tk.Canvas(self.hdr_right, width=ds, height=ds, highlightthickness=0)
        self.status_dot.pack(side=tk.RIGHT, padx=(0, s(5)))
        self.status_dot_oval = self.status_dot.create_oval(1, 1, ds - 1, ds - 1)

        self.hdr_orb = tk.Label(self.hdr, bd=0)
        self.hdr_orb.pack(side=tk.LEFT)
        self.hdr_title = tk.Label(self.hdr, text="Freefall", font=("Segoe UI", 12, "bold"))
        self.hdr_title.pack(side=tk.LEFT, padx=(s(8), 0))

        # ── Ask Pill ──
        self.ask_wrap = tk.Frame(self.outer, padx=s(16))
        self.ask_wrap.pack(fill=tk.X)

        self.ask_box = RoundedBox(
            self.ask_wrap,
            outer_bg=t["surface"],
            fill_bg=t["sunken"],
            border_color=t["hairline_strong"],
            radius=s(11),
            border_width=1.0,
            pad_x=s(8),
            pad_y=s(6),
        )
        self.ask_box.pack(fill=tk.X)

        self.mic_btn = tk.Label(self.ask_box.inner, bd=0, cursor="hand2")
        self.mic_btn.pack(side=tk.LEFT, padx=(0, s(8)))
        self.mic_btn.bind("<Button-1>", lambda _e: self._on_mic_click())

        self.ask_badge = PillButton(
            self.ask_box.inner,
            "Ctrl+⇧+Space",
            self._on_badge_click,
            outer_bg=t["sunken"],
            fill_bg=t["keycap"],
            hover_bg=t["pill_hover"],
            fg=t["ink2"],
            border_color=t["hairline"],
            font=("Segoe UI", 8, "bold"),
            pad_x=s(8),
            pad_y=s(4),
            radius=s(7),
        )
        self.ask_badge.pack(side=tk.RIGHT, padx=(s(8), 0))

        self.prompt_entry = tk.Entry(self.ask_box.inner, font=("Segoe UI", 10), relief=tk.FLAT, bd=0)
        self.prompt_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=s(4))
        self.prompt_placeholder = "Ask Freefall to do something"
        self.has_placeholder = True
        self.prompt_entry.insert(0, self.prompt_placeholder)
        self.prompt_entry.bind("<FocusIn>", self._on_entry_focus_in)
        self.prompt_entry.bind("<FocusOut>", self._on_entry_focus_out)
        self.prompt_entry.bind("<Return>", lambda _e: self._run_text_task())
        self.prompt_entry.bind("<KeyRelease>", lambda _e: self._refresh_ask_badge())

        # Shortcut hint row
        self.hint_row = tk.Frame(self.outer, padx=s(16), pady=s(6))
        self.hint_row.pack(fill=tk.X)
        self.hint_right = tk.Label(self.hint_row, text="Esc × 2 stops", font=("Segoe UI", 8))
        self.hint_right.pack(side=tk.RIGHT)
        self.hint_left = tk.Label(self.hint_row, text="Shortcut: Ctrl+Shift+Space", font=("Segoe UI", 8))
        self.hint_left.pack(side=tk.LEFT)

        # ── Segmented Mode Switcher ──
        self.mode_wrap = tk.Frame(self.outer, padx=s(16), pady=s(2))
        self.mode_wrap.pack(fill=tk.X)

        self.seg_box = RoundedBox(
            self.mode_wrap,
            outer_bg=t["surface"],
            fill_bg=t["segment_bg"],
            border_color=t["hairline"],
            radius=s(10),
            border_width=1.0,
            pad_x=s(4),
            pad_y=s(4),
        )
        self.seg_box.pack(fill=tk.X)

        self.seg_buttons: dict[str, PillButton] = {}
        for mode_id in ("dry-run", "live", "demo"):
            btn = PillButton(
                self.seg_box.inner,
                MODE_META[mode_id][0],
                lambda m=mode_id: self._select_mode(m),
                outer_bg=t["segment_bg"],
                fill_bg=t["segment_bg"],
                hover_bg=t["card"],
                fg=t["ink2"],
                font=("Segoe UI", 9, "bold"),
                pad_x=s(14),
                pad_y=s(5),
                radius=s(7),
                stretch=True,
            )
            btn.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=s(2))
            self.seg_buttons[mode_id] = btn

        self.mode_desc = tk.Label(
            self.mode_wrap, text="", font=("Segoe UI", 8), anchor="w", justify=tk.LEFT, wraplength=s(390)
        )
        self.mode_desc.pack(fill=tk.X, pady=(s(6), s(4)))
        self.mode_wrap.bind("<Configure>", lambda e: self.mode_desc.configure(wraplength=max(s(220), e.width - s(32))))

        # Divider
        self.div1 = tk.Frame(self.outer, height=1)
        self.div1.pack(fill=tk.X, pady=(s(4), 0))

        # ── Middle Content Area ──
        self.body_area = tk.Frame(self.outer, padx=s(16), pady=s(12))
        self.body_area.pack(fill=tk.BOTH, expand=True)

        # Answer Card (hidden until an answer arrives)
        self.answer_box = RoundedBox(
            self.body_area,
            outer_bg=t["surface"],
            fill_bg=t["card"],
            border_color=t["hairline"],
            radius=s(11),
            border_width=1.0,
            pad_x=s(12),
            pad_y=s(10),
        )
        self.answer_hdr = tk.Frame(self.answer_box.inner)
        self.answer_hdr.pack(fill=tk.X)
        self.answer_copy = PillButton(
            self.answer_hdr,
            "Copy",
            self._copy_answer,
            outer_bg=t["card"],
            fill_bg=t["sunken"],
            hover_bg=t["pill_hover"],
            fg=t["ink2"],
            font=("Segoe UI", 8, "bold"),
            pad_x=s(8),
            pad_y=s(2),
        )
        self.answer_copy.pack(side=tk.RIGHT)
        self.answer_title = tk.Label(self.answer_hdr, text="Answer", font=("Segoe UI", 9, "bold"))
        self.answer_title.pack(side=tk.LEFT)
        self.answer_body = tk.Label(
            self.answer_box.inner, text="", font=("Segoe UI", 9), justify=tk.LEFT, anchor="w", wraplength=s(360)
        )
        self.answer_body.pack(fill=tk.X, pady=(s(4), 0))
        self.answer_box.bind(
            "<Configure>", lambda e: self.answer_body.configure(wraplength=max(s(220), e.width - s(36)))
        )

        # Now Card (Active / Last Task Timeline)
        self.now_hdr_lbl = tk.Label(self.body_area, text="Now", font=("Segoe UI", 9, "bold"), anchor="w")
        self.now_box = RoundedBox(
            self.body_area,
            outer_bg=t["surface"],
            fill_bg=t["card"],
            border_color=t["hairline"],
            radius=s(11),
            border_width=1.0,
            pad_x=s(12),
            pad_y=s(10),
        )

        self.now_top = tk.Frame(self.now_box.inner)
        self.now_top.pack(fill=tk.X)

        self.now_stop_pill = PillButton(
            self.now_top,
            "Stop",
            self._stop_task,
            outer_bg=t["card"],
            fill_bg=t["sunken"],
            hover_bg=t["pill_hover"],
            fg=t["ink"],
            border_color=t["hairline"],
            font=("Segoe UI", 8, "bold"),
            pad_x=s(10),
            pad_y=s(4),
            dot_color=t["cutaway"],
        )
        self.now_stop_pill.pack(side=tk.RIGHT)

        self.now_elapsed_lbl = tk.Label(self.now_top, text="0:00", font=("Consolas", 9))
        self.now_elapsed_lbl.pack(side=tk.RIGHT, padx=(s(8), s(8)))

        self.now_task_lbl = tk.Label(self.now_top, text="", font=("Segoe UI", 10, "bold"), anchor="w")
        self.now_task_lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.steps_container = tk.Frame(self.now_box.inner)
        self.steps_container.pack(fill=tk.X, pady=(s(8), 0))

        self.dry_run_bar = tk.Frame(self.now_box.inner)
        self.dry_run_live_pill = PillButton(
            self.dry_run_bar,
            "Run in Live →",
            self._run_current_in_live,
            outer_bg=t["card"],
            fill_bg=t["canopy"],
            hover_bg=t["canopy_deep"],
            fg="#FFFFFF",
            font=("Segoe UI", 8, "bold"),
            pad_x=s(10),
            pad_y=s(4),
        )
        self.dry_run_live_pill.pack(side=tk.RIGHT)
        self.dry_run_note = tk.Label(
            self.dry_run_bar, text="Preview only — nothing clicked", font=("Segoe UI", 8), anchor="w"
        )
        self.dry_run_note.pack(side=tk.LEFT, fill=tk.X, expand=True)

        # Recent / Quick Examples
        self.recent_hdr = tk.Label(self.body_area, text="Quick Examples", font=("Segoe UI", 9, "bold"), anchor="w")
        self.recent_container = tk.Frame(self.body_area)

        # Collapsible Inspector Drawer
        self.inspector_box = RoundedBox(
            self.body_area,
            outer_bg=t["surface"],
            fill_bg=t["sunken"],
            border_color=t["hairline"],
            radius=s(10),
            border_width=1.0,
            pad_x=s(10),
            pad_y=s(8),
        )
        self.insp_tools = tk.Frame(self.inspector_box.inner)
        self.insp_tools.pack(fill=tk.X, pady=(0, s(6)))
        self.insp_btns: list[PillButton] = []
        for label, cb in (
            ("Doctor", self._run_doctor),
            ("Replay", self._run_replay),
            ("Runs", self._open_runs_folder),
            ("Clear", self._clear_logs),
        ):
            b = PillButton(
                self.insp_tools,
                label,
                cb,
                outer_bg=t["sunken"],
                fill_bg=t["card"],
                hover_bg=t["pill_hover"],
                fg=t["ink2"],
                font=("Segoe UI", 8, "bold"),
                pad_x=s(9),
                pad_y=s(3),
            )
            b.pack(side=tk.LEFT, padx=(0, s(6)))
            self.insp_btns.append(b)

        log_scroll_wrap = tk.Frame(self.inspector_box.inner)
        log_scroll_wrap.pack(fill=tk.BOTH, expand=True)
        sb = ttk.Scrollbar(log_scroll_wrap)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.log_text = tk.Text(
            log_scroll_wrap,
            height=8,
            font=("Consolas", 8),
            relief=tk.FLAT,
            bd=0,
            wrap=tk.WORD,
            yscrollcommand=sb.set,
            state=tk.DISABLED,
        )
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb.configure(command=self.log_text.yview)

        # ── Footer ──
        self.div2 = tk.Frame(self.outer, height=1)
        self.div2.pack(fill=tk.X)

        self.footer = tk.Frame(self.outer, padx=s(16), pady=s(9))
        self.footer.pack(fill=tk.X)

        self.insp_toggle_pill = PillButton(
            self.footer,
            "Logs ▾",
            self._toggle_inspector,
            outer_bg=t["surface"],
            fill_bg=t["sunken"],
            hover_bg=t["pill_hover"],
            fg=t["ink2"],
            font=("Segoe UI", 8, "bold"),
            pad_x=s(9),
            pad_y=s(3),
        )
        self.insp_toggle_pill.pack(side=tk.RIGHT)

        self.comp_toggle_pill = PillButton(
            self.footer,
            "Orb",
            self._toggle_companion,
            outer_bg=t["surface"],
            fill_bg=t["canopy_soft"],
            hover_bg=t["pill_hover"],
            fg=t["canopy"],
            font=("Segoe UI", 8, "bold"),
            pad_x=s(9),
            pad_y=s(3),
        )
        self.comp_toggle_pill.pack(side=tk.RIGHT, padx=(0, s(6)))

        mds = s(8)
        self.model_dot = tk.Canvas(self.footer, width=mds, height=mds, highlightthickness=0)
        self.model_dot.pack(side=tk.LEFT, padx=(0, s(6)))
        self.model_dot_oval = self.model_dot.create_oval(1, 1, mds - 1, mds - 1)
        self.model_lbl = tk.Label(self.footer, text="", font=("Segoe UI", 8))
        self.model_lbl.pack(side=tk.LEFT)

        self._render_recent_or_welcome()
        self._refresh_footer_model()

    def _apply_theme(self) -> None:
        t = self.theme
        s = self.s
        self.root.configure(bg=t["surface"])
        self.outer.configure(bg=t["surface"])
        for f in (
            self.hdr,
            self.hdr_right,
            self.ask_wrap,
            self.hint_row,
            self.mode_wrap,
            self.body_area,
            self.recent_container,
            self.footer,
        ):
            f.configure(bg=t["surface"])

        self.hdr_orb.configure(bg=t["surface"])
        self.hdr_title.configure(bg=t["surface"], fg=t["ink"])
        self.status_dot.configure(bg=t["surface"])
        self.status_text.configure(bg=t["surface"], fg=t["ink2"])

        theme_icon = self.icon_renderer.render(
            "sun" if self.theme_name == "dark" else "moon", s(16), t["ink2"], t["surface"]
        )
        self.theme_btn.configure(bg=t["surface"], image=theme_icon)
        self.theme_btn.image = theme_icon

        gear_icon = self.icon_renderer.render("gear", s(16), t["ink2"], t["surface"])
        self.settings_btn.configure(bg=t["surface"], image=gear_icon)
        self.settings_btn.image = gear_icon

        ask_border = t["canopy"] if self.ask_focused else t["hairline_strong"]
        self.ask_box.set_colors(
            outer_bg=t["surface"],
            fill_bg=t["sunken"],
            border_color=ask_border,
            border_width=1.4 if self.ask_focused else 1.0,
        )
        self.mic_btn.configure(bg=t["sunken"])
        self.prompt_entry.configure(
            bg=t["sunken"], fg=t["ink3"] if self.has_placeholder else t["ink"], insertbackground=t["ink"]
        )
        self._refresh_ask_badge()

        self.hint_left.configure(bg=t["surface"], fg=t["ink3"])
        self.hint_right.configure(bg=t["surface"], fg=t["ink3"])

        self.seg_box.set_colors(outer_bg=t["surface"], fill_bg=t["segment_bg"], border_color=t["hairline"])
        self._refresh_mode_ui()

        self.div1.configure(bg=t["hairline"])
        self.div2.configure(bg=t["hairline"])

        self.answer_box.set_colors(outer_bg=t["surface"], fill_bg=t["card"], border_color=t["hairline"])
        self.answer_hdr.configure(bg=t["card"])
        self.answer_copy.configure_pill(outer_bg=t["card"], fill_bg=t["sunken"], hover_bg=t["pill_hover"], fg=t["ink2"])
        self.answer_title.configure(bg=t["card"], fg=t["canopy"])
        self.answer_body.configure(bg=t["card"], fg=t["ink"])

        self.now_hdr_lbl.configure(bg=t["surface"], fg=t["ink2"])
        self.now_box.set_colors(outer_bg=t["surface"], fill_bg=t["card"], border_color=t["hairline"])
        self.now_top.configure(bg=t["card"])
        self.now_task_lbl.configure(bg=t["card"], fg=t["ink"])
        self.now_elapsed_lbl.configure(bg=t["card"], fg=t["ink2"])
        self.steps_container.configure(bg=t["card"])
        self.dry_run_bar.configure(bg=t["card"])
        self.dry_run_note.configure(bg=t["card"], fg=t["hold"])
        self.dry_run_live_pill.configure_pill(
            outer_bg=t["card"], fill_bg=t["canopy"], hover_bg=t["canopy_deep"], fg="#FFFFFF"
        )

        self.recent_hdr.configure(bg=t["surface"], fg=t["ink2"])

        self.inspector_box.set_colors(outer_bg=t["surface"], fill_bg=t["sunken"], border_color=t["hairline"])
        self.insp_tools.configure(bg=t["sunken"])
        for b in self.insp_btns:
            b.configure_pill(outer_bg=t["sunken"], fill_bg=t["card"], hover_bg=t["pill_hover"], fg=t["ink2"])
        self.log_text.configure(bg=t["sunken"], fg=t["ink2"], insertbackground=t["ink"])
        self.log_text.tag_configure("meta", foreground=t["ink3"])
        self.log_text.tag_configure("cmd", foreground=t["sky"])
        self.log_text.tag_configure("answer", foreground=t["landed"])
        self.log_text.tag_configure("warn", foreground=t["hold"])
        self.log_text.tag_configure("err", foreground=t["cutaway"])

        self.model_dot.configure(bg=t["surface"])
        self.model_lbl.configure(bg=t["surface"], fg=t["ink2"])
        self.insp_toggle_pill.configure_pill(
            text="Logs ▴" if self.inspector_open else "Logs ▾",
            outer_bg=t["surface"],
            fill_bg=t["sunken"],
            hover_bg=t["pill_hover"],
            fg=t["ink2"],
        )
        self.comp_toggle_pill.configure_pill(
            outer_bg=t["surface"],
            fill_bg=t["canopy_soft"] if self.companion_enabled_var.get() else t["sunken"],
            hover_bg=t["pill_hover"],
            fg=t["canopy"] if self.companion_enabled_var.get() else t["ink2"],
        )

        self._draw_mic_button()
        self._refresh_status_visuals()
        self._render_steps()
        self._render_recent_or_welcome()
        _apply_dwm_style(self.root, t, rounded=True)

    def _toggle_theme(self) -> None:
        self.theme_name = "light" if self.theme_name == "dark" else "dark"
        self.theme = THEMES[self.theme_name]
        self.prefs["theme"] = self.theme_name
        _save_ui_prefs(self.prefs)
        self._apply_theme()

    def _toggle_companion(self) -> None:
        on = not self.companion_enabled_var.get()
        self.companion_enabled_var.set(on)
        self.prefs["companion"] = on
        _save_ui_prefs(self.prefs)
        self.buddy.set_enabled(on)
        self._apply_theme()

    def _toggle_inspector(self) -> None:
        self.inspector_open = not self.inspector_open
        if self.inspector_open:
            self.root.geometry(f"{self.s(446)}x{self.s(735)}")
            self.inspector_box.pack(fill=tk.BOTH, expand=True, pady=(self.s(10), 0))
        else:
            self.inspector_box.pack_forget()
            self.root.geometry(f"{self.s(446)}x{self.s(600)}")
        self.insp_toggle_pill.configure_pill(text="Logs ▴" if self.inspector_open else "Logs ▾")

    def _draw_mic_button(self) -> None:
        t = self.theme
        listening = self.buddy_state == "listening"
        icon = self.icon_renderer.render("mic_solid" if listening else "mic_ring", self.s(30), t["canopy"], t["sunken"])
        self.mic_btn.configure(image=icon)
        self.mic_btn.image = icon

    def _refresh_status_visuals(self) -> None:
        t = self.theme
        s = self.buddy_state
        color_map = {
            "idle": t["landed"],
            "listening": t["canopy"],
            "thinking": t["canopy"],
            "working": t["canopy"],
            "paused": t["hold"],
            "waiting": t["hold"],
            "error": t["cutaway"],
            "done": t["landed"],
        }
        word_map = {
            "idle": "Waiting for you",
            "listening": "Listening",
            "thinking": "Thinking",
            "working": "Working",
            "paused": "Paused",
            "waiting": "Waiting for you",
            "error": "Error",
            "done": "Done",
        }
        dot_c = color_map.get(s, t["landed"])
        self.status_dot.itemconfigure(self.status_dot_oval, fill=dot_c, outline="")
        self.status_text.configure(text=word_map.get(s, "Ready"))

        orb = self.orb_renderer.render(self.s(22), s, t, t["surface"], self.anim_phase)
        self.hdr_orb.configure(image=orb)
        self.hdr_orb.image = orb
        self._draw_mic_button()

    def _select_mode(self, mode_id: str) -> None:
        if self.running:
            return
        if mode_id != "live":
            self.live_confirmed = False
        self.mode_var.set(mode_id)
        self.prefs["mode"] = mode_id
        _save_ui_prefs(self.prefs)
        self._refresh_mode_ui()

    def _refresh_mode_ui(self) -> None:
        t = self.theme
        active = self.mode_var.get()
        for m_id, btn in self.seg_buttons.items():
            if m_id == active:
                fg = t["hold"] if m_id == "live" else t["ink"]
                btn.configure_pill(
                    outer_bg=t["segment_bg"], fill_bg=t["segment_active"], hover_bg=t["segment_active"], fg=fg
                )
            else:
                btn.configure_pill(outer_bg=t["segment_bg"], fill_bg=t["segment_bg"], hover_bg=t["card"], fg=t["ink2"])
        self.mode_desc.configure(bg=t["surface"], fg=t["ink2"], text=MODE_META[active][1])

    def _refresh_footer_model(self) -> None:
        _sync_user_env()
        t = self.theme
        cfg = _load_user_config()
        provider = str(cfg.get("provider", "gemini:gemini-3.1-flash-lite"))
        short_model = provider.split(":", 1)[1] if ":" in provider else provider
        req_key = _required_key_for_provider(provider)
        ok = True if req_key is None else bool(os.environ.get(req_key))
        self.model_dot.itemconfigure(self.model_dot_oval, fill=t["landed"] if ok else t["hold"], outline="")
        status = short_model if ok else f"{short_model} (set key in ⚙)"
        self.model_lbl.configure(text=status)

    def _on_entry_focus_in(self, _e=None) -> None:
        self.ask_focused = True
        self.ask_box.set_colors(
            outer_bg=self.theme["surface"],
            fill_bg=self.theme["sunken"],
            border_color=self.theme["canopy"],
            border_width=1.4,
        )
        if self.has_placeholder:
            self.prompt_entry.delete(0, tk.END)
            self.prompt_entry.configure(fg=self.theme["ink"])
            self.has_placeholder = False
            self._refresh_ask_badge()

    def _on_entry_focus_out(self, _e=None) -> None:
        self.ask_focused = False
        self.ask_box.set_colors(
            outer_bg=self.theme["surface"],
            fill_bg=self.theme["sunken"],
            border_color=self.theme["hairline_strong"],
            border_width=1.0,
        )
        if not self.prompt_entry.get().strip():
            self.has_placeholder = True
            self.prompt_entry.delete(0, tk.END)
            self.prompt_entry.insert(0, self.prompt_placeholder)
            self.prompt_entry.configure(fg=self.theme["ink3"])
            self._refresh_ask_badge()

    def _get_prompt_text(self) -> str:
        if self.has_placeholder:
            return ""
        return self.prompt_entry.get().strip()

    def _refresh_ask_badge(self) -> None:
        t = self.theme
        if self._get_prompt_text():
            self.ask_badge.configure_pill(
                text="Run ↵",
                outer_bg=t["sunken"],
                fill_bg=t["canopy"],
                hover_bg=t["canopy_deep"],
                fg="#FFFFFF",
                border_color="",
            )
        else:
            self.ask_badge.configure_pill(
                text="Ctrl+⇧+Space",
                outer_bg=t["sunken"],
                fill_bg=t["keycap"],
                hover_bg=t["pill_hover"],
                fg=t["ink2"],
                border_color=t["hairline"],
            )

    def _on_badge_click(self) -> None:
        if self._get_prompt_text():
            self._run_text_task()
        else:
            self._on_mic_click()

    def _on_mic_click(self) -> None:
        if self.running:
            self._stop_task()
            return
        self._run_voice_task()

    def _copy_answer(self) -> None:
        if not self.last_answer_text:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self.last_answer_text)
        self.answer_copy.configure_pill(text="Copied")
        self.root.after(1200, lambda: self.answer_copy.configure_pill(text="Copy"))

    def _render_steps(self) -> None:
        for child in self.steps_container.winfo_children():
            child.destroy()
        t = self.theme
        s = self.s
        if not self.current_task and not self.steps:
            self.now_hdr_lbl.pack_forget()
            self.now_box.pack_forget()
            return

        self.now_hdr_lbl.pack(fill=tk.X, pady=(0, s(6)))
        self.now_box.pack(fill=tk.X, pady=(0, s(10)))
        self.now_task_lbl.configure(
            text=self.current_task if len(self.current_task) <= 28 else self.current_task[:25] + "..."
        )

        if self.running:
            self.now_stop_pill.configure_pill(
                text="Stop",
                outer_bg=t["card"],
                fill_bg=t["sunken"],
                hover_bg=t["pill_hover"],
                fg=t["ink"],
                border_color=t["hairline"],
                dot_color=t["cutaway"],
                command=self._stop_task,
            )
        elif self.voice_waiting:
            self.now_stop_pill.configure_pill(
                text="Listen again",
                outer_bg=t["card"],
                fill_bg=t["canopy_soft"],
                hover_bg=t["pill_hover"],
                fg=t["canopy"],
                border_color="",
                dot_color="",
                command=self._run_voice_task,
            )
        else:
            self.now_stop_pill.configure_pill(
                text="Re-run",
                outer_bg=t["card"],
                fill_bg=t["canopy_soft"],
                hover_bg=t["pill_hover"],
                fg=t["canopy"],
                border_color="",
                dot_color="",
                command=lambda: self._rerun_task(self.current_task),
            )

        for step in self.steps[-6:]:
            row = tk.Frame(self.steps_container, bg=t["card"], pady=s(2))
            row.pack(fill=tk.X)

            ds = s(16)
            dot_c = tk.Canvas(row, width=ds, height=ds, bg=t["card"], highlightthickness=0)
            dot_c.pack(side=tk.LEFT, padx=(0, s(8)))
            if step.status == "done":
                dot_c.create_oval(1, 1, ds - 1, ds - 1, fill=t["canopy_soft"], outline=t["canopy"], width=1.2)
                dot_c.create_line(s(4), s(8), s(7), s(11), s(12), s(5), fill=t["canopy"], width=1.6, capstyle=tk.ROUND)
            elif step.status == "denied":
                dot_c.create_oval(1, 1, ds - 1, ds - 1, fill=t["sunken"], outline=t["cutaway"], width=1.2)
                dot_c.create_text(ds / 2, ds / 2, text="×", fill=t["cutaway"], font=("Segoe UI", 8, "bold"))
            else:
                dot_c.create_oval(2, 2, ds - 2, ds - 2, fill="", outline=t["hold"], width=1.8)

            dur_txt = f"{step.duration_s:.1f} s" if step.duration_s is not None else "..."
            tk.Label(row, text=dur_txt, font=("Consolas", 8), bg=t["card"], fg=t["ink3"]).pack(
                side=tk.RIGHT, padx=(s(6), 0)
            )

            fg = t["ink"] if step.status == "active" else t["ink2"]
            font = ("Segoe UI", 9, "bold" if step.status == "active" else "normal")
            tk.Label(row, text=step.title, font=font, bg=t["card"], fg=fg, anchor="w").pack(
                side=tk.LEFT, fill=tk.X, expand=True
            )

        if not self.running and self.current_run_mode == "dry-run" and self.steps and not self.voice_waiting:
            self.dry_run_bar.pack(fill=tk.X, pady=(s(8), 0))
        else:
            self.dry_run_bar.pack_forget()

    def _render_recent_or_welcome(self) -> None:
        for child in self.recent_container.winfo_children():
            child.destroy()
        t = self.theme
        s = self.s
        if self.running:
            self.recent_hdr.pack_forget()
            self.recent_container.pack_forget()
            return

        if not self.recent_runs:
            self.recent_hdr.configure(text="Quick Examples")
            self.recent_hdr.pack(fill=tk.X, pady=(s(2), s(6)))
            self.recent_container.pack(fill=tk.X)
            for sample in (
                "Check what is on my screen and summarize",
                "Open Notepad and type hello",
                "Scroll down",
            ):
                card = RoundedBox(
                    self.recent_container,
                    outer_bg=t["surface"],
                    fill_bg=t["card"],
                    border_color=t["hairline"],
                    radius=s(9),
                    border_width=1.0,
                    pad_x=s(10),
                    pad_y=s(7),
                )
                card.pack(fill=tk.X, pady=(0, s(6)))
                card.configure(cursor="hand2")
                arr = tk.Label(
                    card.inner, text="→", font=("Segoe UI", 9, "bold"), bg=t["card"], fg=t["canopy"], cursor="hand2"
                )
                arr.pack(side=tk.RIGHT)
                lbl = tk.Label(
                    card.inner,
                    text=sample,
                    font=("Segoe UI", 9),
                    bg=t["card"],
                    fg=t["ink2"],
                    anchor="w",
                    cursor="hand2",
                )
                lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)
                for wdg in (card, card.inner, lbl, arr):
                    wdg.bind("<Button-1>", lambda _e, txt=sample: self._fill_and_focus(txt))
            return

        self.recent_hdr.configure(text="Recent")
        self.recent_hdr.pack(fill=tk.X, pady=(s(2), s(6)))
        self.recent_container.pack(fill=tk.X)
        for item in self.recent_runs[:3]:
            card = RoundedBox(
                self.recent_container,
                outer_bg=t["surface"],
                fill_bg=t["card"],
                border_color=t["hairline"],
                radius=s(9),
                border_width=1.0,
                pad_x=s(10),
                pad_y=s(7),
            )
            card.pack(fill=tk.X, pady=(0, s(6)))
            card.configure(cursor="hand2")
            tm = tk.Label(
                card.inner,
                text=f"{item.elapsed_s:.1f} s",
                font=("Consolas", 8),
                bg=t["card"],
                fg=t["ink3"],
                cursor="hand2",
            )
            tm.pack(side=tk.RIGHT)
            dot_col = (
                t["landed"] if item.status == "done" else (t["hold"] if item.status == "stopped" else t["cutaway"])
            )
            dot = tk.Label(card.inner, text="●", font=("Segoe UI", 8), bg=t["card"], fg=dot_col, cursor="hand2")
            dot.pack(side=tk.LEFT, padx=(0, s(6)))
            short = item.task if len(item.task) <= 32 else item.task[:29] + "..."
            lbl = tk.Label(
                card.inner, text=short, font=("Segoe UI", 9), bg=t["card"], fg=t["ink"], anchor="w", cursor="hand2"
            )
            lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)
            for wdg in (card, card.inner, dot, lbl, tm):
                wdg.bind("<Button-1>", lambda _e, t_txt=item.task: self._rerun_task(t_txt))

    def _fill_and_focus(self, sample: str) -> None:
        self._on_entry_focus_in()
        self.prompt_entry.delete(0, tk.END)
        self.prompt_entry.insert(0, sample)
        self._refresh_ask_badge()
        self.prompt_entry.focus_set()

    def _run_current_in_live(self) -> None:
        if self.running or not self.current_task or self.voice_waiting:
            return
        self._select_mode("live")
        self._rerun_task(self.current_task)

    def _rerun_task(self, task_text: str) -> None:
        if not task_text or self.running:
            return
        self._fill_and_focus(task_text)
        self._run_text_task()

    def _append_log(self, line: str, tag: str | None = None) -> None:
        self.raw_logs.append((line, tag))
        if len(self.raw_logs) > 400:
            self.raw_logs.pop(0)
        self.log_text.configure(state=tk.NORMAL)
        if tag:
            self.log_text.insert(tk.END, line + "\n", tag)
        else:
            self.log_text.insert(tk.END, line + "\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _clear_logs(self) -> None:
        self.raw_logs.clear()
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.delete("1.0", tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _ensure_live_confirmed(self, task: str | None = None) -> bool:
        """Confirm once per Live session so repeated runs do not re-prompt."""
        if self.live_confirmed:
            return True
        if task is None:
            title = "Start Live Voice Mode?"
            body = (
                "Freefall will listen to your microphone and control your real mouse and keyboard.\n\n"
                "You will only be asked once while staying in Live mode.\n"
                "Emergency stop: press Esc twice within 1 second (or click Stop in the Freefall window)."
            )
        else:
            title = "Start Live Mode?"
            body = (
                "Live mode will control your real mouse and keyboard.\n\n"
                "You will only be asked once while staying in Live mode.\n"
                "Emergency stop: press Esc twice within 1 second (or click Stop in the Freefall window).\n\n"
                f"Task: {task}"
            )
        ok = messagebox.askyesno(title, body, icon="warning")
        if ok:
            self.live_confirmed = True
        return bool(ok)

    def _run_text_task(self) -> None:
        if self.running:
            return
        task = self._get_prompt_text()
        mode = self.mode_var.get()
        if mode == "demo" and not task:
            task = "show me a dry run"
        if not task:
            self.prompt_entry.focus_set()
            return

        if mode == "demo":
            args = ["run", "--provider", "fake:demo", "--decider", "local", "--text", task]
            self._launch_worker(args, task_title=task, mode="demo", start_state="thinking", minimize=False)
            return

        if mode == "live":
            if not self._ensure_live_confirmed(task=task):
                return
            args = ["run", "--live", "--yes-live", "--text", task]
            self._launch_worker(
                args,
                task_title=task,
                mode="live",
                start_state="thinking",
                minimize=bool(self.minimize_live_var.get()),
            )
            return

        args = ["run", "--dry-run", "--text", task]
        self._launch_worker(args, task_title=task, mode="dry-run", start_state="thinking", minimize=False)

    def _run_voice_task(self) -> None:
        if self.running:
            return
        mode = self.mode_var.get()
        if mode == "demo":
            mode = "dry-run"
        if mode == "live":
            if not self._ensure_live_confirmed():
                return
            args = ["run", "--voice", "--live", "--yes-live"]
        else:
            args = ["run", "--voice", "--dry-run"]
        self.voice_waiting = True
        self._launch_worker(
            args,
            task_title="Listening — speak now...",
            mode=mode,
            start_state="listening",
            minimize=False,
        )

    def _run_doctor(self) -> None:
        if self.running:
            return
        if not self.inspector_open:
            self._toggle_inspector()
        self._launch_worker(
            ["doctor"], task_title="System Doctor Check", mode="doctor", start_state="working", minimize=False
        )

    def _run_replay(self) -> None:
        if self.running:
            return
        if not self.inspector_open:
            self._toggle_inspector()
        self._launch_worker(
            ["replay", "runs"], task_title="Replay Latest Run", mode="replay", start_state="working", minimize=False
        )

    def _open_runs_folder(self) -> None:
        RUNS_DIR.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(RUNS_DIR))

    def _launch_worker(
        self, cli_args: list[str], *, task_title: str, mode: str, start_state: str, minimize: bool
    ) -> None:
        py_exe = _resolve_python()
        if not py_exe.exists() or not WORKER_PATH.exists():
            messagebox.showerror("Setup Missing", f"Cannot find Freefall runtime:\n{py_exe}")
            return
        _sync_user_env()

        self.running = True
        self.current_task = task_title
        self.current_run_mode = mode
        if start_state != "listening":
            self.voice_waiting = False
        self.steps = []
        self.last_answer_text = ""
        self.last_error_text = ""
        self.answer_box.pack_forget()
        self.dry_run_bar.pack_forget()
        self.run_started_at = time.monotonic()
        self._set_buddy(start_state, "Listening" if start_state == "listening" else "Thinking")

        self._render_recent_or_welcome()
        self._render_steps()
        self._refresh_status_visuals()
        self._append_log(f"--- {mode}: freefall {' '.join(cli_args)} ---", "meta")

        if minimize:
            self.was_hidden_for_run = True
            self.buddy.set_enabled(True)
            self.root.iconify()
        else:
            self.was_hidden_for_run = False

        def spawn() -> None:
            env = os.environ.copy()
            env["PYTHONUNBUFFERED"] = "1"
            env["PYTHONIOENCODING"] = "utf-8"
            src_dir = str(REPO_DIR / "src")
            prev_pp = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = f"{src_dir}{os.pathsep}{prev_pp}" if prev_pp else src_dir
            mic_id = str(self.prefs.get("mic_device", "")).strip()
            if mic_id:
                env["FREEFALL_UI_MIC_DEVICE"] = mic_id
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                self.proc = subprocess.Popen(
                    [str(py_exe), "-u", str(WORKER_PATH), *cli_args],
                    cwd=str(REPO_DIR),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=env,
                    creationflags=flags,
                )
            except Exception as exc:
                self.events.put(("error", str(exc)))
                self.events.put(("done", -1))
                return
            threading.Thread(target=self._reader_thread, args=(self.proc,), daemon=True).start()

        self.root.after(260 if minimize else 10, spawn)

    def _reader_thread(self, proc: subprocess.Popen[str]) -> None:
        try:
            assert proc.stdout is not None
            for raw in proc.stdout:
                line = raw.rstrip("\r\n")
                if line.startswith(CONFIRM_PREFIX):
                    try:
                        payload = json.loads(line[len(CONFIRM_PREFIX) :])
                    except Exception:
                        payload = {"action": line, "reason": "confirmation required"}
                    self.events.put(("confirm", payload))
                elif line.startswith(MIC_PREFIX):
                    try:
                        self.events.put(("mic", float(line[len(MIC_PREFIX) :])))
                    except Exception:
                        pass
                elif line.startswith(POS_PREFIX):
                    try:
                        self.events.put(("pos", json.loads(line[len(POS_PREFIX) :])))
                    except Exception:
                        pass
                else:
                    self.events.put(("line", line))
        except Exception as exc:
            self.events.put(("error", f"Reader error: {exc}"))
        code = proc.wait()
        self.events.put(("done", code))

    def _set_buddy(self, state: str, label: str | None = None) -> None:
        self.buddy_state = state
        self.companion_label = label or ""
        self.buddy.set_state(state, label)

    def _stop_task(self) -> None:
        if not self.running or self.proc is None:
            return
        self._set_buddy("paused", "Paused")
        self._refresh_status_visuals()
        self.buddy.close_confirm()
        self._append_log("Stopping Freefall...", "warn")
        try:
            if self.proc.stdin:
                self.proc.stdin.write("__STOP__\n")
                self.proc.stdin.flush()
        except Exception:
            pass
        proc_ref = self.proc
        self.root.after(1500, lambda: self._force_terminate(proc_ref))

    def _force_terminate(self, proc_ref: subprocess.Popen[str] | None) -> None:
        if proc_ref is not None and proc_ref is self.proc and proc_ref.poll() is None:
            try:
                proc_ref.terminate()
            except Exception:
                pass

    def on_companion_stop(self) -> None:
        if self.running:
            self._stop_task()
        else:
            self.restore_from_companion()

    def restore_from_companion(self) -> None:
        if self.root.state() == "iconic":
            self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.prompt_entry.focus_set()

    def _send_confirm_reply(self, allowed: bool) -> None:
        if self.proc is not None and self.proc.stdin is not None:
            try:
                self.proc.stdin.write("__CONFIRM_ALLOW__\n" if allowed else "__CONFIRM_DENY__\n")
                self.proc.stdin.flush()
            except Exception:
                pass
        if self.steps and self.steps[-1].status == "active":
            if not allowed:
                self.steps[-1].status = "denied"
                self.steps[-1].duration_s = max(0.1, time.monotonic() - self.steps[-1].started_at)
        if allowed:
            self._set_buddy("working", "Working")
        else:
            self._set_buddy("paused", "Paused")
        self._render_steps()
        self._refresh_status_visuals()
        self._append_log(f"Confirmation: {'Allowed' if allowed else 'Denied'}", "answer" if allowed else "warn")

    def _handle_output_line(self, line: str) -> None:
        now = time.monotonic()

        m_voice = re.search(r"\]\s+voice intent:\s+(.+)$", line) or re.search(r"\]\s+voice final:\s+(.+)$", line)
        if m_voice:
            heard = _extract_quoted_text(m_voice.group(1).strip())
            self.voice_waiting = False
            self.current_task = heard
            self._set_buddy("thinking", "Thinking")
            self.steps.append(
                StepItem("voice", f'Heard "{heard}"', status="done", duration_s=max(0.1, now - self.run_started_at))
            )
            self._render_steps()
            self._refresh_status_visuals()
            self._append_log(line, "cmd")
            return

        if re.search(r"\]\s+turn\s+\d+:", line):
            self._set_buddy("thinking", "Thinking")
            self._refresh_status_visuals()
            self._append_log(line, "cmd")
            return

        m_cmd = re.search(r"\]\s+cmd\s+(\d+\.\d+)\s+(.+)$", line)
        if m_cmd:
            cid, raw_cmd = m_cmd.group(1), m_cmd.group(2).strip()
            if self.steps and self.steps[-1].status == "active":
                self.steps[-1].status = "done"
                self.steps[-1].duration_s = max(0.1, now - self.steps[-1].started_at)

            m_ans = re.match(r"^(answer|say)\s+(.+)$", raw_cmd, re.I)
            if m_ans:
                txt = _extract_quoted_text(m_ans.group(2).strip())
                self.last_answer_text = txt
                self.answer_body.configure(text=txt)
                if self.now_hdr_lbl.winfo_manager():
                    self.answer_box.pack(fill=tk.X, pady=(0, self.s(10)), before=self.now_hdr_lbl)
                else:
                    self.answer_box.pack(fill=tk.X, pady=(0, self.s(10)))

            title, _ = _humanize_command(raw_cmd)
            if self.current_run_mode == "dry-run":
                title = f"Preview: {title}"
            self.steps.append(StepItem(cid, title, status="active", started_at=now))
            self._set_buddy("working", "Working")
            self._render_steps()
            self._refresh_status_visuals()
            self._append_log(line, "answer" if m_ans else "cmd")
            return

        if "  would post:" in line:
            m_pos = re.search(r"mouse_(?:move|down|drag)\(([-\d.]+),([-\d.]+)\)", line)
            if m_pos:
                self.buddy.fly_to(float(m_pos.group(1)), float(m_pos.group(2)), ripple="mouse_down" in line)

        if "  gate:" in line or "  would post:" in line:
            if self.steps and self.steps[-1].status == "active":
                self.steps[-1].status = "denied" if "deny" in line else "done"
                self.steps[-1].duration_s = max(0.1, now - self.steps[-1].started_at)
                self._render_steps()
            self._append_log(line, "meta")
            return

        if "DENIED" in line or "REFUSED" in line or "SKIPPED" in line:
            if self.steps and self.steps[-1].status == "active":
                self.steps[-1].status = "denied"
                self.steps[-1].duration_s = max(0.1, now - self.steps[-1].started_at)
                self._render_steps()
            self._append_log(line, "warn")
            return

        if "KILL SWITCH" in line or "interrupted" in line.lower():
            self._set_buddy("paused", "Paused")
            self._refresh_status_visuals()
            self._append_log(line, "warn")
            return

        m_res = re.search(r"\]\s+result:\s+(.+)$", line)
        if m_res:
            res_txt = m_res.group(1)
            if self.steps and self.steps[-1].status == "active":
                self.steps[-1].status = "done"
                self.steps[-1].duration_s = max(0.1, now - self.steps[-1].started_at)
                self._render_steps()
            self._append_log(line, "answer" if res_txt.startswith("done") else "warn")
            return

        if "FAIL" in line or "error:" in line.lower() or "provider error" in line.lower():
            short_err = re.sub(r"^\[[^\]]+\]\s*", "", line).strip()
            if len(short_err) > 34:
                short_err = short_err[:31] + "..."
            self.last_error_text = short_err or "Error"
            self._set_buddy("error", self.last_error_text)
            self._refresh_status_visuals()
            self._append_log(line, "err")
            return

        self._append_log(line, "meta" if line.startswith("[") else None)

    def _poll_events(self) -> None:
        while True:
            try:
                kind, payload = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "mic":
                self.buddy.set_mic_level(float(payload))
            elif kind == "pos" and isinstance(payload, dict):
                self.buddy.fly_to(
                    float(payload.get("x", 0.0)),
                    float(payload.get("y", 0.0)),
                    ripple=bool(payload.get("ripple", False)),
                )
            elif kind == "line":
                self._handle_output_line(str(payload))
            elif kind == "error":
                self.last_error_text = str(payload)[:34]
                self._set_buddy("error", self.last_error_text)
                self._refresh_status_visuals()
                self._append_log(str(payload), "err")
            elif kind == "confirm":
                info = payload if isinstance(payload, dict) else {}
                summary = str(info.get("action") or info.get("raw") or "Confirm action")
                self._set_buddy("waiting", "Waiting for you")
                self._refresh_status_visuals()
                self.buddy.request_confirm(summary, 60.0, self._send_confirm_reply)
            elif kind == "done":
                code = int(payload) if isinstance(payload, int) else -1
                self.buddy.close_confirm()
                self.proc = None
                self.running = False
                elapsed = max(0.1, time.monotonic() - self.run_started_at)
                if self.steps and self.steps[-1].status == "active":
                    self.steps[-1].status = "done" if code == 0 else "denied"
                    self.steps[-1].duration_s = max(0.1, time.monotonic() - self.steps[-1].started_at)

                if code == 0 and self.buddy_state != "error":
                    self._set_buddy("done", "Done")
                    status_tag = "done"
                elif self.buddy_state == "paused":
                    self._set_buddy("paused", "Paused")
                    status_tag = "stopped"
                else:
                    self._set_buddy("error", self.last_error_text or f"Stopped ({code})")
                    status_tag = "error"

                if self.current_run_mode not in {"doctor", "replay"} and self.current_task and not self.voice_waiting:
                    self.recent_runs.insert(
                        0,
                        RecentRun(self.current_task, self.current_run_mode, status_tag, elapsed, self.last_answer_text),
                    )
                    self.recent_runs = self.recent_runs[:6]

                if self.was_hidden_for_run:
                    self.was_hidden_for_run = False
                    self.restore_from_companion()

                self._render_steps()
                self._render_recent_or_welcome()
                self._refresh_status_visuals()
                self._append_log(f"--- Finished (exit {code}) ---", "meta")
        self.root.after(60, self._poll_events)

    def _tick_animation(self) -> None:
        if self.running and self.run_started_at > 0:
            elapsed = int(max(0, time.monotonic() - self.run_started_at))
            self.now_elapsed_lbl.configure(text=f"{elapsed // 60}:{elapsed % 60:02d}")
        if self.buddy_state in {"listening", "thinking"}:
            self.anim_phase = (self.anim_phase + 0.14) % 1.0
            self._refresh_status_visuals()
        self.root.after(110, self._tick_animation)

    def _start_global_hotkey(self) -> None:
        if sys.platform != "win32":
            return

        def hook_thread() -> None:
            user32 = ctypes.windll.user32
            if not user32.RegisterHotKey(None, HOTKEY_ID, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_SPACE):
                return
            msg = wintypes.MSG()
            try:
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                        self.root.after(0, self.restore_from_companion)
            finally:
                user32.UnregisterHotKey(None, HOTKEY_ID)

        threading.Thread(target=hook_thread, name="freefall-hotkey", daemon=True).start()

    def _open_settings(self) -> None:
        t = self.theme
        s = self.s
        cfg = _load_user_config()
        win = tk.Toplevel(self.root)
        win.title("Freefall Settings")
        win.configure(bg=t["surface"])
        win.resizable(False, False)
        win.geometry(f"{s(490)}x{s(580)}")
        win.transient(self.root)
        win.grab_set()
        try:
            win.iconphoto(False, self.app_icon_photo)
            win.iconbitmap(str(ICON_PATH))
        except Exception:
            pass
        _apply_dwm_style(win, t, rounded=True)

        box = tk.Frame(win, bg=t["surface"], padx=s(18), pady=s(16))
        box.pack(fill=tk.BOTH, expand=True)

        tk.Label(box, text="Model, Voice & Safety", font=("Segoe UI", 11, "bold"), bg=t["surface"], fg=t["ink"]).pack(
            anchor="w", pady=(0, s(8))
        )

        provider_var = tk.StringVar(value=str(cfg.get("provider", PROVIDER_PRESETS[0])))
        decider_var = tk.StringVar(value=str(cfg.get("decider", DECIDER_PRESETS[0])))
        stt_var = tk.StringVar(value=str(cfg.get("stt", STT_PRESETS[0])))
        turns_var = tk.StringVar(value=str(cfg.get("max_turns", 0)))

        mics = _list_input_mics()
        cur_mic_id = str(self.prefs.get("mic_device", ""))
        mic_labels = [lbl for _, lbl in mics]
        mic_label_to_id = {lbl: mid for mid, lbl in mics}
        cur_mic_label = next((lbl for mid, lbl in mics if mid == cur_mic_id), mic_labels[0])
        mic_var = tk.StringVar(value=cur_mic_label)

        for lbl, var, values in (
            ("Model:", provider_var, PROVIDER_PRESETS),
            ("Decider:", decider_var, DECIDER_PRESETS),
            ("Voice STT:", stt_var, STT_PRESETS),
            ("Microphone:", mic_var, mic_labels),
        ):
            row = tk.Frame(box, bg=t["surface"])
            row.pack(fill=tk.X, pady=s(4))
            tk.Label(row, text=lbl, width=14, anchor="w", font=("Segoe UI", 9), bg=t["surface"], fg=t["ink2"]).pack(
                side=tk.LEFT
            )
            ttk.Combobox(
                row, textvariable=var, values=values, state="readonly" if lbl == "Microphone:" else "normal"
            ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        t_row = tk.Frame(box, bg=t["surface"])
        t_row.pack(fill=tk.X, pady=s(4))
        tk.Label(
            t_row, text="Max Turns:", width=14, anchor="w", font=("Segoe UI", 9), bg=t["surface"], fg=t["ink2"]
        ).pack(side=tk.LEFT)
        tk.Entry(
            t_row, textvariable=turns_var, bg=t["sunken"], fg=t["ink"], insertbackground=t["ink"], relief=tk.FLAT
        ).pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=s(4))

        tk.Checkbutton(
            box,
            text="Minimize main window while running Live mode",
            variable=self.minimize_live_var,
            bg=t["surface"],
            fg=t["ink2"],
            selectcolor=t["sunken"],
            activebackground=t["surface"],
            activeforeground=t["ink"],
            font=("Segoe UI", 9),
            bd=0,
            highlightthickness=0,
        ).pack(anchor="w", pady=(s(8), s(4)))

        tk.Frame(box, height=1, bg=t["hairline"]).pack(fill=tk.X, pady=s(10))
        tk.Label(
            box,
            text="API Keys (Windows User Environment)",
            font=("Segoe UI", 10, "bold"),
            bg=t["surface"],
            fg=t["ink"],
        ).pack(anchor="w", pady=(0, s(6)))

        key_vars: dict[str, tk.StringVar] = {}
        for env_name, label in API_KEY_VARS:
            row = tk.Frame(box, bg=t["surface"])
            row.pack(fill=tk.X, pady=s(3))
            tk.Label(row, text=label, width=14, anchor="w", font=("Segoe UI", 9), bg=t["surface"], fg=t["ink2"]).pack(
                side=tk.LEFT
            )
            is_set = bool(os.environ.get(env_name) or _read_user_env(env_name))
            tk.Label(
                row,
                text="Set" if is_set else "Empty",
                width=6,
                anchor="w",
                font=("Segoe UI", 8, "bold"),
                bg=t["surface"],
                fg=t["landed"] if is_set else t["ink3"],
            ).pack(side=tk.LEFT)
            v = tk.StringVar()
            tk.Entry(
                row, textvariable=v, show="*", bg=t["sunken"], fg=t["ink"], insertbackground=t["ink"], relief=tk.FLAT
            ).pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=s(3))
            key_vars[env_name] = v

        tk.Label(
            box,
            text="Leave blank to keep existing key. Stored only in Windows User env.",
            font=("Segoe UI", 8),
            bg=t["surface"],
            fg=t["ink3"],
        ).pack(anchor="w", pady=(s(6), s(12)))

        def save_and_close() -> None:
            try:
                turns = int(turns_var.get().strip() or "0")
            except ValueError:
                messagebox.showerror("Invalid Value", "Max Turns must be an integer.", parent=win)
                return
            _save_user_config(
                {
                    "provider": provider_var.get().strip(),
                    "decider": decider_var.get().strip(),
                    "stt": stt_var.get().strip(),
                    "max_turns": turns,
                }
            )
            self.prefs["minimize_live"] = bool(self.minimize_live_var.get())
            self.prefs["mic_device"] = mic_label_to_id.get(mic_var.get(), "")
            _save_ui_prefs(self.prefs)
            for env_name, v in key_vars.items():
                val = v.get().strip()
                if val:
                    _write_user_env(env_name, val)
            self._refresh_footer_model()
            win.destroy()

        btns = tk.Frame(box, bg=t["surface"])
        btns.pack(fill=tk.X)
        PillButton(
            btns,
            "Save",
            save_and_close,
            outer_bg=t["surface"],
            fill_bg=t["canopy"],
            hover_bg=t["canopy_deep"],
            fg="#FFFFFF",
            pad_x=s(16),
            pad_y=s(6),
        ).pack(side=tk.RIGHT)
        PillButton(
            btns,
            "Cancel",
            win.destroy,
            outer_bg=t["surface"],
            fill_bg=t["sunken"],
            hover_bg=t["pill_hover"],
            fg=t["ink2"],
            pad_x=s(14),
            pad_y=s(6),
        ).pack(side=tk.RIGHT, padx=(0, s(8)))

    def _on_close(self) -> None:
        if self.running and self.proc is not None:
            self._stop_task()
            self.root.after(250, self.root.destroy)
            return
        self.buddy.destroy()
        self.root.destroy()


def main() -> None:
    _enable_dpi_awareness()
    root = tk.Tk()
    FreefallApp(root)
    root.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        try:
            ERROR_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            ERROR_LOG_PATH.write_text(traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        raise

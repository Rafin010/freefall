"""Freefall Windows Cursor Companion — Studio-grade HD Drop-Orb without box clutter.

Implements the official DropShape geometry, 3D glass gradient + seamless rim,
7 pure-visual cursor states (no text/pill box clutter during normal operation),
curved Bézier flight + 12-dot trail, voice-reactive concentric rings, and
floating confirmation pill when Live safety confirmation is required.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import math
import os
from pathlib import Path
import sys
import time
import tkinter as tk
from typing import Callable

from PIL import Image, ImageDraw, ImageFilter, ImageFont

if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
else:
    _user32 = None
    _gdi32 = None

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
WS_EX_NOACTIVATE = 0x08000000

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
HWND_TOPMOST = -1
SW_SHOWNOACTIVATE = 4

ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
DIB_RGB_COLORS = 0
BI_RGB = 0


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_byte),
        ("BlendFlags", ctypes.c_byte),
        ("SourceConstantAlpha", ctypes.c_byte),
        ("AlphaFormat", ctypes.c_byte),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


if _user32 is not None:
    _user32.UpdateLayeredWindow.argtypes = [
        wintypes.HWND,
        wintypes.HDC,
        ctypes.POINTER(wintypes.POINT),
        ctypes.POINTER(wintypes.SIZE),
        wintypes.HDC,
        ctypes.POINTER(wintypes.POINT),
        wintypes.COLORREF,
        ctypes.POINTER(_BLENDFUNCTION),
        wintypes.DWORD,
    ]
    _user32.UpdateLayeredWindow.restype = wintypes.BOOL


def _hex_rgba(h: str, alpha: int = 255) -> tuple[int, int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), alpha


def _lerp_rgb(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def _load_font(size_px: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    win_dir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    fonts_dir = win_dir / "Fonts"
    candidates = ("seguisb.ttf", "segoeuib.ttf", "segoeui.ttf") if bold else ("segoeui.ttf", "seguisb.ttf")
    for name in candidates:
        p = fonts_dir / name
        if p.exists():
            try:
                return ImageFont.truetype(str(p), size_px)
            except Exception:
                pass
    return ImageFont.load_default()


def _cursor_pos() -> tuple[float, float]:
    if _user32 is None:
        return 400.0, 300.0
    pt = wintypes.POINT()
    if _user32.GetCursorPos(ctypes.byref(pt)):
        return float(pt.x), float(pt.y)
    return 400.0, 300.0


def _drop_points(
    ox: float, oy: float, k: float, inset: float = 0.0
) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float], float, float, float]:
    """Compute DropShape geometry centered at (16, 16) with smooth inset offset (in 28pt space)."""
    cx = ox + 16.0 * k
    cy = oy + 16.0 * k
    r = max(1.0, (9.0 - inset) * k)
    # Shift tip inward along the 45-deg bisector by inset * sqrt(2) so border width is uniform
    tip_shift = inset * 1.41421356
    tx = ox + (3.0 + tip_shift) * k
    ty = oy + (3.0 + tip_shift) * k
    dx = cx - tx
    dy = cy - ty
    dist = max(r + 0.5, math.hypot(dx, dy))
    # Exact tangent points from (tx, ty) to circle (cx, cy, r)
    base_ang = math.atan2(ty - cy, tx - cx)
    alpha = math.acos(max(-1.0, min(1.0, r / dist)))
    p1 = (cx + r * math.cos(base_ang - alpha), cy + r * math.sin(base_ang - alpha))
    p2 = (cx + r * math.cos(base_ang + alpha), cy + r * math.sin(base_ang + alpha))
    return (tx, ty), p1, p2, cx, cy, r


def _build_drop_mask(w: int, h: int, ox: float, oy: float, k: float, inset: float = 0.0) -> Image.Image:
    """Build a seamless single-piece silhouette mask for DropShape with clean tangent lines."""
    tip, p1, p2, cx, cy, r = _drop_points(ox, oy, k, inset=inset)
    mask = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(mask)
    md.polygon([tip, p1, (cx, cy), p2], fill=255)
    md.ellipse((cx - r, cy - r, cx + r, cy + r), fill=255)
    return mask


def _smooth_gradient(w: int, h: int, c_hi: str, c_mid: str, c_deep: str, cx: float, cy: float, r: float) -> Image.Image:
    """Generate a smooth 3D-lit diagonal + radial dome gradient."""
    hi = _hex_rgba(c_hi)[:3]
    mid = _hex_rgba(c_mid)[:3]
    deep = _hex_rgba(c_deep)[:3]
    gw, gh = 96, 96
    grad = Image.new("RGBA", (gw, gh), (0, 0, 0, 0))
    px = grad.load()
    # Map center and radius to 96x96 space
    gcx = (cx / max(1.0, w)) * gw
    gcy = (cy / max(1.0, h)) * gh
    gr = max(8.0, (r / max(1.0, w)) * gw)
    for y in range(gh):
        for x in range(gw):
            # Diagonal light + subtle dome curvature
            diag = (x + y) / (2.0 * (gw - 1))
            d_rim = min(1.0, math.hypot(x - gcx + gr * 0.25, y - gcy + gr * 0.25) / (gr * 1.45))
            u = 0.65 * diag + 0.35 * d_rim
            rgb = _lerp_rgb(hi, mid, u * 2.0) if u < 0.5 else _lerp_rgb(mid, deep, (u - 0.5) * 2.0)
            px[x, y] = (*rgb, 255)
    return grad.resize((w, h), Image.Resampling.BICUBIC)


def render_drop_orb_pil(
    out_px: int,
    state: str,
    theme: dict,
    *,
    orb_pt: float = 28.0,
    tilt_deg: float = 0.0,
    scale_mult: float = 1.0,
    shimmer_phase: float = 0.0,
    bg_rgba: tuple[int, int, int, int] = (0, 0, 0, 0),
    with_glow: bool = True,
    ss: int = 8,
) -> Image.Image:
    """Studio-grade 8x supersampled Drop-Orb renderer shared by window icon, header, and cursor buddy."""
    w = out_px * ss
    h = out_px * ss

    # Compute scale factor mapping 28x28 space cleanly into out_px * ss
    # When with_glow=True, orb occupies ~orb_pt inside out_px canvas; when False (tight icon), fills ~90% of out_px.
    if with_glow:
        k = (orb_pt / max(1.0, float(out_px))) * (out_px * ss) / 28.0 * scale_mult
    else:
        k = (w * 0.90) / 28.0 * scale_mult

    # Center DropShape visually (visual mass center ~14.4, 14.4)
    ox = w / 2.0 - 15.2 * k
    oy = h / 2.0 - 15.2 * k

    if state in {"waiting", "paused"}:
        c_hi, c_mid, c_deep = "#FFD36B", theme["hold"], theme["hold_deep"]
        glow_hex, glow_a, glow_rad, glow_y = theme["hold"], 125, 6.5, 2.8
    elif state == "error":
        c_hi, c_mid, c_deep = "#FF7E98", theme["cutaway"], "#C82349"
        glow_hex, glow_a, glow_rad, glow_y = theme["cutaway"], 120, 6.0, 2.8
    elif state == "done":
        c_hi, c_mid, c_deep = theme["canopy_hi"], theme["canopy"], theme["canopy_deep"]
        glow_hex, glow_a, glow_rad, glow_y = theme["landed"], 115, 6.5, 2.5
    elif state == "working":
        c_hi, c_mid, c_deep = theme["canopy_hi"], theme["canopy"], theme["canopy_deep"]
        glow_hex, glow_a, glow_rad, glow_y = theme["canopy"], 145, 8.0, 3.5
    else:
        c_hi, c_mid, c_deep = theme["canopy_hi"], theme["canopy"], theme["canopy_deep"]
        glow_hex, glow_a, glow_rad, glow_y = theme["canopy"], 115, 6.0, 2.8

    # 1. Outer seamless white rim silhouette (zero line/arc joint artifacts)
    outer_mask = _build_drop_mask(w, h, ox, oy, k, inset=0.0)
    # Inner body inset by crisp 1.25pt
    rim_pt = 1.25
    inner_mask = _build_drop_mask(w, h, ox, oy, k, inset=rim_pt)

    # White rim layer
    rim_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    rim_fill = Image.new("RGBA", (w, h), (255, 255, 255, 248))
    rim_layer.paste(rim_fill, (0, 0), outer_mask)

    # 2. Inner 3D dome gradient body
    _, _, _, cx, cy, r = _drop_points(ox, oy, k, inset=rim_pt)
    grad = _smooth_gradient(w, h, c_hi, c_mid, c_deep, cx, cy, r)
    body = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    body.paste(grad, (0, 0), inner_mask)

    # 3. Subtle inner bounce highlight on bottom-right rim for studio depth
    bounce = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    bd_b = ImageDraw.Draw(bounce, "RGBA")
    bd_b.arc(
        (cx - r * 0.88, cy - r * 0.88, cx + r * 0.88, cy + r * 0.88),
        start=15,
        end=95,
        fill=(255, 235, 220, 62),
        width=max(2, int(1.1 * k)),
    )
    bounce_masked = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    bounce_masked.paste(bounce, (0, 0), inner_mask)
    body = Image.alpha_composite(body, bounce_masked)

    # 4. Thinking diagonal shimmer band clipped inside inner_mask
    if state == "thinking":
        shim_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shim_layer, "RGBA")
        sweep = (-24.0 + 48.0 * (shimmer_phase % 1.0)) * k
        bw = 10.5 * k
        sd.polygon(
            [
                (cx + sweep - bw, cy - 22 * k),
                (cx + sweep + bw, cy - 22 * k),
                (cx + sweep + bw - 14 * k, cy + 22 * k),
                (cx + sweep - bw - 14 * k, cy + 22 * k),
            ],
            fill=(255, 255, 255, 165),
        )
        sky_rgb = _hex_rgba(theme["sky"])[:3]
        sd.polygon(
            [
                (cx + sweep + 2 * k, cy - 22 * k),
                (cx + sweep + bw + 4 * k, cy - 22 * k),
                (cx + sweep + bw - 10 * k, cy + 22 * k),
                (cx + sweep + 2 * k - 14 * k, cy + 22 * k),
            ],
            fill=(*sky_rgb, 105),
        )
        shim_layer = shim_layer.filter(ImageFilter.GaussianBlur(radius=max(1, round(1.0 * k))))
        shim_masked = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        shim_masked.paste(shim_layer, (0, 0), inner_mask)
        body = Image.alpha_composite(body, shim_masked)

    # 5. Soft feathered tilted specular glass highlight (matching freefall-logo-dark.png)
    hl = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    hd = ImageDraw.Draw(hl, "RGBA")
    hx = ox + 12.2 * k
    hy = oy + 12.2 * k
    hrx, hry = 4.6 * k, 2.8 * k
    ang = math.radians(-45.0)
    ca, sa = math.cos(ang), math.sin(ang)
    pts = [
        (
            hx + (hrx * math.cos(th)) * ca - (hry * math.sin(th)) * sa,
            hy + (hrx * math.cos(th)) * sa + (hry * math.sin(th)) * ca,
        )
        for th in ((i / 32.0) * 2.0 * math.pi for i in range(32))
    ]
    hd.polygon(pts, fill=(255, 255, 255, 108))
    hl = hl.filter(ImageFilter.GaussianBlur(radius=max(1, round(0.45 * k))))
    hl_masked = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    hl_masked.paste(hl, (0, 0), inner_mask)
    body = Image.alpha_composite(body, hl_masked)

    # Combine seamless white rim + 3D inner body
    orb_full = Image.alpha_composite(rim_layer, body)

    # 6. Crisp state glyphs on top
    gd = ImageDraw.Draw(orb_full, "RGBA")
    if state in {"paused", "waiting"}:
        bw = max(2.0, 2.0 * k)
        bh = max(4.0, 6.6 * k)
        gap = 1.5 * k
        gd.rounded_rectangle((cx - gap - bw, cy - bh / 2, cx - gap, cy + bh / 2), radius=bw / 2, fill="white")
        gd.rounded_rectangle((cx + gap, cy - bh / 2, cx + gap + bw, cy + bh / 2), radius=bw / 2, fill="white")
    elif state == "error":
        ew = max(2.0, 2.0 * k)
        gd.rounded_rectangle((cx - ew / 2, cy - 4.5 * k, cx + ew / 2, cy + 1.1 * k), radius=ew / 2, fill="white")
        gd.ellipse((cx - ew / 2, cy + 2.3 * k, cx + ew / 2, cy + 2.3 * k + ew), fill="white")
    elif state == "done":
        cw = max(2, int(2.1 * k))
        gd.line(
            [(cx - 3.4 * k, cy + 0.3 * k), (cx - 0.7 * k, cy + 2.9 * k), (cx + 3.8 * k, cy - 2.4 * k)],
            fill="white",
            width=cw,
            joint="curve",
        )

    # 7. Soft ambient glow shadow behind DropShape
    if with_glow:
        glow_rgb = _hex_rgba(glow_hex)[:3]
        glow_src = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        glow_solid = Image.new("RGBA", (w, h), (*glow_rgb, glow_a))
        glow_src.paste(glow_solid, (0, round(glow_y * k * 0.25)), outer_mask)
        glow_blur = glow_src.filter(ImageFilter.GaussianBlur(radius=max(2, round(glow_rad * k * 0.16))))
        composed = Image.alpha_composite(glow_blur, orb_full)
    else:
        composed = orb_full

    if abs(tilt_deg) >= 0.5:
        composed = composed.rotate(-tilt_deg, resample=Image.Resampling.BICUBIC, center=(w / 2.0, h / 2.0))

    if bg_rgba[3] > 0:
        bg_img = Image.new("RGBA", (w, h), bg_rgba)
        composed = Image.alpha_composite(bg_img, composed)

    return composed.resize((out_px, out_px), Image.Resampling.LANCZOS)


class LayeredAlphaWindow:
    """Native Windows 32-bit premultiplied BGRA layered window."""

    def __init__(self, master: tk.Misc, *, click_through: bool) -> None:
        self.win = tk.Toplevel(master)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.update_idletasks()
        self.hwnd = int(self.win.winfo_id())
        if _user32 is not None:
            ex = _user32.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
            flags = WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE
            if click_through:
                flags |= WS_EX_TRANSPARENT
            _user32.SetWindowLongW(self.hwnd, GWL_EXSTYLE, ex | flags)
        self.visible = False
        self.win.withdraw()

    def show_bitmap(self, img: Image.Image, dst_x: int, dst_y: int) -> None:
        if not self.win.winfo_exists() or _user32 is None or _gdi32 is None:
            return
        if not self.visible:
            _user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            self.visible = True

        w, h = img.size
        pre = img.convert("RGBa")
        r, g, b, a = pre.split()
        bgra = Image.merge("RGBA", (b, g, r, a)).tobytes()

        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = BI_RGB

        hdc_screen = _user32.GetDC(None)
        hdc_mem = _gdi32.CreateCompatibleDC(hdc_screen)
        bits = ctypes.c_void_p()
        hbmp = _gdi32.CreateDIBSection(hdc_screen, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        if hbmp and bits:
            ctypes.memmove(bits, bgra, len(bgra))
            old = _gdi32.SelectObject(hdc_mem, hbmp)
            pt_dst = wintypes.POINT(int(dst_x), int(dst_y))
            sz = wintypes.SIZE(w, h)
            pt_src = wintypes.POINT(0, 0)
            blend = _BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
            _user32.UpdateLayeredWindow(
                self.hwnd,
                hdc_screen,
                ctypes.byref(pt_dst),
                ctypes.byref(sz),
                hdc_mem,
                ctypes.byref(pt_src),
                0,
                ctypes.byref(blend),
                ULW_ALPHA,
            )
            _gdi32.SelectObject(hdc_mem, old)
            _gdi32.DeleteObject(hbmp)
        _gdi32.DeleteDC(hdc_mem)
        _user32.ReleaseDC(None, hdc_screen)

    def hide(self) -> None:
        self.visible = False
        if self.win.winfo_exists():
            self.win.withdraw()

    def destroy(self) -> None:
        self.visible = False
        if self.win.winfo_exists():
            self.win.destroy()


@dataclass
class BuddyFlight:
    """Quadratic Bezier flight from S to T arcing upward (ported from Flight.swift)."""

    start_x: float
    start_y: float
    ctrl_x: float
    ctrl_y: float
    end_x: float
    end_y: float
    duration: float
    start_time: float
    scale: float

    @classmethod
    def plan(cls, sx: float, sy: float, tx: float, ty: float, now: float, scale: float) -> BuddyFlight:
        dx, dy = tx - sx, ty - sy
        d = max(0.001, math.hypot(dx, dy))
        mid_x, mid_y = (sx + tx) / 2.0, (sy + ty) / 2.0
        nx, ny = -dy / d, dx / d
        if ny > 0 or (ny == 0 and nx > 0):
            nx, ny = -nx, -ny
        lift = min(d * 0.22, 110.0 * scale)
        dur = min(max(d / (900.0 * scale), 0.55), 1.2)
        return cls(sx, sy, mid_x + nx * lift, mid_y + ny * lift, tx, ty, dur, now, scale)

    @staticmethod
    def ease_in_out_cubic(u: float) -> float:
        return 4.0 * u * u * u if u < 0.5 else 1.0 - ((-2.0 * u + 2.0) ** 3) / 2.0

    def progress(self, t: float) -> float:
        return min(max((t - self.start_time) / self.duration, 0.0), 1.0)

    def finished(self, t: float) -> bool:
        return t >= self.start_time + self.duration

    def point(self, e: float) -> tuple[float, float]:
        a = (1.0 - e) ** 2
        b = 2.0 * (1.0 - e) * e
        c = e * e
        return (
            a * self.start_x + b * self.ctrl_x + c * self.end_x,
            a * self.start_y + b * self.ctrl_y + c * self.end_y,
        )

    def tangent(self, e: float) -> tuple[float, float]:
        return (
            2.0 * (1.0 - e) * (self.ctrl_x - self.start_x) + 2.0 * e * (self.end_x - self.ctrl_x),
            2.0 * (1.0 - e) * (self.ctrl_y - self.start_y) + 2.0 * e * (self.end_y - self.ctrl_y),
        )

    def pose(self, t: float) -> tuple[tuple[float, float], float, float]:
        u = self.progress(t)
        e = self.ease_in_out_cubic(u)
        tx, ty = self.tangent(e)
        angle = math.degrees(math.atan2(ty, tx)) + 135.0
        while angle > 180.0:
            angle -= 360.0
        while angle < -180.0:
            angle += 360.0
        w = math.sin(math.pi * u)
        tilt = max(-40.0, min(40.0, angle * w))
        return self.point(e), tilt, 1.0 + 0.12 * w

    def trail(self, t: float) -> list[tuple[float, float, float, float]]:
        if self.finished(t):
            return []
        out: list[tuple[float, float, float, float]] = []
        n = 12
        step = 0.022
        for i in range(1, n + 1):
            ts = t - i * step
            if ts <= self.start_time:
                break
            k = (i - 1) / (n - 1)
            px, py = self.point(self.ease_in_out_cubic(self.progress(ts)))
            size = (7.5 - 6.2 * k) * self.scale
            alpha = 0.50 * (1.0 - k)
            out.append((px, py, size, alpha))
        return out


class CompanionArtist:
    """Cached HD renderer for the cursor Drop-Orb and the safety ConfirmPill."""

    def __init__(self, scale: float) -> None:
        self.scale = scale
        self._drop_base_cache: dict[tuple, Image.Image] = {}
        self._font_label = _load_font(max(12, round(12.5 * scale)), bold=True)
        self._font_sub = _load_font(max(11, round(11.5 * scale)), bold=False)

    def render_drop_sprite(
        self,
        state: str,
        theme: dict,
        *,
        tilt_deg: float = 0.0,
        scale_mult: float = 1.0,
        shimmer_phase: float = 0.0,
    ) -> Image.Image:
        q_tilt = round(tilt_deg * 2) / 2.0
        q_scale = round(scale_mult, 2)
        q_shim = round((shimmer_phase % 1.0) * 18) % 18 if state == "thinking" else 0
        key = (state, theme["surface"], q_tilt, q_scale, q_shim, round(self.scale, 2))
        if key in self._drop_base_cache:
            return self._drop_base_cache[key]

        out_px = max(48, round(72 * self.scale))
        orb_pt = 30.0 * self.scale
        final = render_drop_orb_pil(
            out_px,
            state,
            theme,
            orb_pt=orb_pt,
            tilt_deg=q_tilt,
            scale_mult=q_scale,
            shimmer_phase=q_shim / 18.0,
            with_glow=True,
            ss=6,
        )
        if len(self._drop_base_cache) > 180:
            self._drop_base_cache.clear()
        self._drop_base_cache[key] = final
        return final

    def render_confirm_pill(
        self, summary: str, remaining: float, total: float, theme: dict
    ) -> tuple[Image.Image, tuple[int, int, int, int], tuple[int, int, int, int]]:
        """Render floating ConfirmPill capsule only when safety confirmation is required."""
        s = self.scale
        secs = max(0, math.ceil(remaining))
        if len(summary) > 38:
            summary = summary[:35] + "..."
        in_txt = f"in {secs} s"

        dummy = Image.new("RGBA", (10, 10))
        dd = ImageDraw.Draw(dummy)
        sb = dd.textbbox((0, 0), summary, font=self._font_label)
        ib = dd.textbbox((0, 0), in_txt, font=self._font_sub)
        cb = dd.textbbox((0, 0), "Cancel", font=self._font_label)
        nb = dd.textbbox((0, 0), "Now", font=self._font_label)

        sw = sb[2] - sb[0]
        iw = ib[2] - ib[0]
        cw = (cb[2] - cb[0]) + round(20 * s)
        nw = (nb[2] - nb[0]) + round(20 * s)

        h_pill = max(32, round(36 * s))
        ring_d = round(22 * s)
        pad_l = round(7 * s)
        gap = round(8 * s)
        btn_h = round(24 * s)
        pad_r = round(7 * s)

        w_pill = pad_l + ring_d + gap + sw + gap + iw + gap + 1 + gap + cw + round(4 * s) + nw + pad_r
        margin = round(10 * s)
        W = w_pill + margin * 2
        H = h_pill + margin * 2

        ss = 2
        px0, py0 = margin * ss, margin * ss
        pw, ph = w_pill * ss, h_pill * ss

        sh = Image.new("RGBA", (W * ss, H * ss), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh, "RGBA")
        sd.rounded_rectangle((px0, py0 + 2 * ss, px0 + pw, py0 + ph + 2 * ss), radius=ph // 2, fill=(0, 0, 0, 110))
        sh = sh.filter(ImageFilter.GaussianBlur(radius=max(2, round(4 * s * ss))))

        fg = Image.new("RGBA", (W * ss, H * ss), (0, 0, 0, 0))
        fd = ImageDraw.Draw(fg, "RGBA")
        fd.rounded_rectangle(
            (px0, py0, px0 + pw, py0 + ph),
            radius=ph // 2,
            fill=_hex_rgba(theme["surface"], 248),
            outline=_hex_rgba(theme["hairline_strong"], 235),
            width=max(1, ss),
        )

        rx = px0 + pad_l * ss
        ry = py0 + (ph - ring_d * ss) // 2
        rd = ring_d * ss
        rw = max(2, round(2.2 * s * ss))
        fd.ellipse((rx, ry, rx + rd, ry + rd), outline=_hex_rgba(theme["ink"], 35), width=rw)
        frac = max(0.02, min(1.0, remaining / max(1.0, total)))
        fd.arc(
            (rx, ry, rx + rd, ry + rd), start=-90, end=-90 + 360 * frac, fill=_hex_rgba(theme["hold"], 255), width=rw
        )
        f_num = _load_font(max(20, round(10.5 * s * ss)), bold=True)
        fd.text((rx + rd // 2, ry + rd // 2), str(secs), fill=_hex_rgba(theme["ink"], 255), font=f_num, anchor="mm")

        f_lbl = _load_font(max(22, round(12.0 * s * ss)), bold=True)
        f_sub = _load_font(max(22, round(11.5 * s * ss)), bold=False)
        tx = rx + rd + gap * ss
        cy_m = py0 + ph // 2
        fd.text((tx, cy_m), summary, fill=_hex_rgba(theme["ink"], 255), font=f_lbl, anchor="lm")
        ix = tx + sw * ss + gap * ss
        fd.text((ix, cy_m), in_txt, fill=_hex_rgba(theme["ink2"], 255), font=f_sub, anchor="lm")

        div_x = ix + iw * ss + gap * ss
        fd.line(
            [(div_x, py0 + round(8 * s * ss)), (div_x, py0 + ph - round(8 * s * ss))],
            fill=_hex_rgba(theme["hairline_strong"], 220),
            width=max(1, ss // 2),
        )

        cx0 = div_x + gap * ss
        cy0 = py0 + (ph - btn_h * ss) // 2
        fd.rounded_rectangle(
            (cx0, cy0, cx0 + cw * ss, cy0 + btn_h * ss), radius=(btn_h * ss) // 2, fill=_hex_rgba(theme["ink"], 22)
        )
        fd.text((cx0 + (cw * ss) // 2, cy_m), "Cancel", fill=_hex_rgba(theme["ink"], 255), font=f_lbl, anchor="mm")

        nx0 = cx0 + cw * ss + round(4 * s * ss)
        fd.rounded_rectangle(
            (nx0, cy0, nx0 + nw * ss, cy0 + btn_h * ss), radius=(btn_h * ss) // 2, fill=_hex_rgba(theme["canopy"], 32)
        )
        fd.text((nx0 + (nw * ss) // 2, cy_m), "Now", fill=_hex_rgba(theme["canopy"], 255), font=f_lbl, anchor="mm")

        out = Image.alpha_composite(sh, fg).resize((W, H), Image.Resampling.LANCZOS)
        cancel_rect = (cx0 // ss, cy0 // ss, (cx0 + cw * ss) // ss, (cy0 + btn_h * ss) // ss)
        now_rect = (nx0 // ss, cy0 // ss, (nx0 + nw * ss) // ss, (cy0 + btn_h * ss) // ss)
        return out, cancel_rect, now_rect


class CursorBuddyController:
    """Pure icon-only cursor companion + safety ConfirmPill when confirmation is needed."""

    def __init__(
        self,
        root: tk.Tk,
        scale: float,
        get_theme: Callable[[], dict],
        on_stop: Callable[[], None],
        on_restore: Callable[[], None],
    ) -> None:
        self.root = root
        self.scale = scale
        self.get_theme = get_theme
        self.on_stop = on_stop
        self.on_restore = on_restore

        self.artist = CompanionArtist(scale)
        self.orb_win = LayeredAlphaWindow(root, click_through=True)
        self.confirm_win = LayeredAlphaWindow(root, click_through=False)

        self.enabled = True
        self.state = "idle"
        self.raw_mic = 0.0
        self.mic_level = 0.0

        px, py = _cursor_pos()
        self.tip_x = px + 24.0 * scale
        self.tip_y = py + 20.0 * scale
        self.vx = 0.0
        self.vy = 0.0

        self.flight: BuddyFlight | None = None
        self.ripple: tuple[float, float, float] | None = None
        self.burst_start: float | None = None
        self.error_start: float | None = None
        self.state_reset_at: float | None = None
        self.last_state_change = time.monotonic()
        self.last_advance = 0.0

        self.confirm_summary: str | None = None
        self.confirm_total = 60.0
        self.confirm_start = 0.0
        self.confirm_cb: Callable[[bool], None] | None = None
        self._cancel_rect = (0, 0, 0, 0)
        self._now_rect = (0, 0, 0, 0)

        self.confirm_win.win.bind("<Button-1>", self._on_confirm_click)
        self._tick_job: str | None = None

    def start(self) -> None:
        if self._tick_job is None:
            self._tick()

    def set_enabled(self, on: bool) -> None:
        self.enabled = on
        if not on:
            self.orb_win.hide()
            self.confirm_win.hide()

    def set_mic_level(self, level: float) -> None:
        self.raw_mic = max(0.0, min(1.0, float(level)))

    def set_state(self, state: str, text: str | None = None) -> None:
        now = time.monotonic()
        if state != self.state:
            self.last_state_change = now
        self.state = state
        self.error_start = now if state == "error" else None
        if state == "done":
            self.burst_start = now
        self.state_reset_at = (now + 4.0) if state in {"error", "done"} else None
        if state != "waiting":
            self.confirm_summary = None
            self.confirm_cb = None
            self.confirm_win.hide()
        if state in {"idle", "paused", "error"}:
            self.flight = None

    def fly_to(self, tx: float, ty: float, *, ripple: bool = True) -> None:
        now = time.monotonic()
        self.flight = BuddyFlight.plan(self.tip_x, self.tip_y, tx, ty, now, self.scale)
        self._pending_ripple = ripple

    def request_confirm(self, summary: str, total_s: float, on_reply: Callable[[bool], None]) -> None:
        self.confirm_summary = summary
        self.confirm_total = max(1.0, total_s)
        self.confirm_start = time.monotonic()
        self.confirm_cb = on_reply
        self.set_state("waiting", "Waiting for you")

    def close_confirm(self) -> None:
        self.confirm_summary = None
        self.confirm_cb = None
        self.confirm_win.hide()

    def _on_confirm_click(self, event) -> None:
        if self.confirm_summary is None:
            return
        x, y = event.x, event.y
        cx0, cy0, cx1, cy1 = self._cancel_rect
        nx0, ny0, nx1, ny1 = self._now_rect
        cb = self.confirm_cb
        if cx0 <= x <= cx1 and cy0 <= y <= cy1:
            self.close_confirm()
            if cb:
                cb(False)
            return
        if nx0 <= x <= nx1 and ny0 <= y <= ny1:
            self.close_confirm()
            if cb:
                cb(True)

    def _tick(self) -> None:
        try:
            self._advance_and_render()
        except Exception:
            pass
        self._tick_job = self.root.after(28, self._tick)

    def _advance_and_render(self) -> None:
        if not self.enabled:
            return
        now = time.monotonic()
        dt = (1.0 / 35.0) if self.last_advance == 0.0 else min(0.05, max(0.004, now - self.last_advance))
        self.last_advance = now

        tau = 0.04 if self.raw_mic > self.mic_level else 0.18
        self.mic_level += (self.raw_mic - self.mic_level) * (1.0 - math.exp(-dt / tau))
        if self.state != "listening":
            self.raw_mic = 0.0

        if self.state_reset_at is not None and now >= self.state_reset_at:
            self.state_reset_at = None
            self.set_state("idle", "")

        tilt = 0.0
        scale_mult = 1.0
        trail: list[tuple[float, float, float, float]] = []

        if self.flight is not None:
            (self.tip_x, self.tip_y), tilt, scale_mult = self.flight.pose(now)
            trail = self.flight.trail(now)
            if self.flight.finished(now):
                ex, ey = self.flight.end_x, self.flight.end_y
                self.flight = None
                tilt = 0.0
                scale_mult = 1.0
                trail = []
                if getattr(self, "_pending_ripple", True):
                    self.ripple = (ex, ey, now)
        elif self.state not in {"working", "waiting"}:
            px, py = _cursor_pos()
            tx = px + 24.0 * self.scale
            ty = py + 20.0 * self.scale
            k = 120.0
            damp = 2.0 * math.sqrt(k) * 0.72
            ax = k * (tx - self.tip_x) - damp * self.vx
            ay = k * (ty - self.tip_y) - damp * self.vy
            self.vx += ax * dt
            self.vy += ay * dt
            self.tip_x += self.vx * dt
            self.tip_y += self.vy * dt

        breath = 0.0
        if self.flight is None and (now - self.last_state_change) > 2.0:
            breath = (1.0 - math.cos(2.0 * math.pi * (now - self.last_state_change - 2.0) / 3.6)) / 2.0
        scale_mult *= 1.0 + 0.035 * breath
        breath_dy = -1.5 * self.scale * breath

        shake_dx = 0.0
        if self.error_start is not None and (now - self.error_start) < 0.4:
            el = now - self.error_start
            shake_dx = 6.0 * self.scale * math.sin(el / 0.4 * 3.0 * 2.0 * math.pi) * (1.0 - el / 0.4)

        if self.ripple is not None and (now - self.ripple[2]) > 0.6:
            self.ripple = None
        if self.burst_start is not None and (now - self.burst_start) > 0.7:
            self.burst_start = None

        cx = self.tip_x + 14.0 * self.scale + shake_dx
        cy = self.tip_y + 14.0 * self.scale + breath_dy

        if self.confirm_summary is not None:
            rem = max(0.0, self.confirm_total - (now - self.confirm_start))
            if rem <= 0.0 and self.confirm_cb is not None:
                cb = self.confirm_cb
                self.close_confirm()
                cb(False)

        theme = self.get_theme()
        self._render_orb_overlay(cx, cy, tilt, scale_mult, trail, theme, now)
        self._render_confirm_overlay(cx, cy, theme, now)

    def _render_orb_overlay(
        self,
        cx: float,
        cy: float,
        tilt: float,
        scale_mult: float,
        trail: list[tuple[float, float, float, float]],
        theme: dict,
        now: float,
    ) -> None:
        s = self.scale
        pad = 58.0 * s
        pts_x = [cx]
        pts_y = [cy]
        for tx, ty, _, _ in trail:
            pts_x.append(tx + 14.0 * s)
            pts_y.append(ty + 14.0 * s)
        if self.ripple is not None:
            pts_x.append(self.ripple[0])
            pts_y.append(self.ripple[1])

        min_x = int(math.floor(min(pts_x) - pad))
        min_y = int(math.floor(min(pts_y) - pad))
        max_x = int(math.ceil(max(pts_x) + pad))
        max_y = int(math.ceil(max(pts_y) + pad))
        W = max(90, max_x - min_x)
        H = max(90, max_y - min_y)

        canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))

        # 1. Curved flight trail dots (2x AA)
        if trail:
            t_layer = Image.new("RGBA", (W * 2, H * 2), (0, 0, 0, 0))
            td = ImageDraw.Draw(t_layer, "RGBA")
            for tx, ty, diam, alpha in trail:
                px = ((tx + 14.0 * s) - min_x) * 2.0
                py = ((ty + 14.0 * s) - min_y) * 2.0
                rr = max(1.5, diam)
                td.ellipse((px - rr, py - rr, px + rr, py + rr), fill=_hex_rgba(theme["canopy"], int(255 * alpha)))
            canvas.alpha_composite(t_layer.resize((W, H), Image.Resampling.LANCZOS), dest=(0, 0))

        # 2. Click landing ripple
        if self.ripple is not None:
            rx, ry, rt0 = self.ripple
            rk = max(0.0, min(1.0, (now - rt0) / 0.6))
            rad = (5.0 + 18.0 * rk) * s
            alpha = int(255 * 0.75 * (1.0 - rk))
            self._draw_aa_ring(canvas, rx - min_x, ry - min_y, rad, theme["canopy"], alpha, 2.2 * s)

        ocx = cx - min_x
        ocy = cy - min_y

        # 3. Listening voice-reactive concentric rings
        if self.state == "listening":
            lv = max(0.08, self.mic_level)
            pulse = 0.10 * math.sin(now * 5.0)
            r1 = (12.0 * (1.06 + (lv + pulse) * 0.72)) * s
            r2 = (12.0 * (1.42 + (lv + pulse) * 1.12)) * s
            a1 = int(255 * min(0.75, 0.36 + lv * 0.45))
            a2 = int(255 * min(0.45, 0.18 + lv * 0.28))
            self._draw_aa_ring(canvas, ocx, ocy, r1, theme["canopy"], a1, 3.0 * s)
            self._draw_aa_ring(canvas, ocx, ocy, r2, theme["canopy"], a2, 2.4 * s)

        # 4. Done emerald burst ring
        if self.burst_start is not None:
            bk = max(0.0, min(1.0, (now - self.burst_start) / 0.7))
            br = (10.0 + 22.0 * bk) * s
            ba = int(255 * 0.68 * (1.0 - bk))
            self._draw_aa_ring(canvas, ocx, ocy, br, theme["landed"], ba, 2.4 * s)

        # 5. Studio-grade HD Drop-Orb
        shim_phase = (now % 1.1) / 1.1
        sprite = self.artist.render_drop_sprite(
            self.state, theme, tilt_deg=tilt, scale_mult=scale_mult, shimmer_phase=shim_phase
        )
        canvas.alpha_composite(sprite, dest=(round(ocx - sprite.width / 2.0), round(ocy - sprite.height / 2.0)))
        self.orb_win.show_bitmap(canvas, min_x, min_y)

    @staticmethod
    def _draw_aa_ring(
        canvas: Image.Image, cx: float, cy: float, radius: float, color_hex: str, alpha: int, width_px: float
    ) -> None:
        if alpha <= 2 or radius <= 2:
            return
        pad = int(math.ceil(radius + width_px + 4))
        size = max(12, pad * 2)
        ss = 2
        ring = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
        rd = ImageDraw.Draw(ring, "RGBA")
        c = size * ss / 2.0
        r = radius * ss
        rd.ellipse(
            (c - r, c - r, c + r, c + r),
            outline=_hex_rgba(color_hex, alpha),
            width=max(2, round(width_px * ss)),
        )
        aa = ring.resize((size, size), Image.Resampling.LANCZOS)
        canvas.alpha_composite(aa, dest=(round(cx - size / 2.0), round(cy - size / 2.0)))

    def _render_confirm_overlay(self, cx: float, cy: float, theme: dict, now: float) -> None:
        if self.confirm_summary is None:
            self.confirm_win.hide()
            return
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        rem = max(0.0, self.confirm_total - (now - self.confirm_start))
        img, cancel_r, now_r = self.artist.render_confirm_pill(self.confirm_summary, rem, self.confirm_total, theme)
        self._cancel_rect = cancel_r
        self._now_rect = now_r
        pw, ph = img.size
        px = max(8, min(sw - pw - 8, round(cx - pw / 2.0)))
        py = round(cy + 22.0 * self.scale)
        if py + ph > sh - 12:
            py = max(8, round(cy - 22.0 * self.scale - ph))
        self.confirm_win.show_bitmap(img, px, py)

    def destroy(self) -> None:
        if self._tick_job is not None:
            try:
                self.root.after_cancel(self._tick_job)
            except Exception:
                pass
            self._tick_job = None
        self.orb_win.destroy()
        self.confirm_win.destroy()

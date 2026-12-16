# Freefall Windows Desktop UI & Cursor Companion

Native Windows desktop window and per-pixel alpha cursor companion modeled on
Freefall's design system (`app/Sources/FreefallClient/UI/Theme.swift`,
`BuddyViews.swift`, `Flight.swift`, and `PopoverView.swift`).

## Features

- **Popover window** (`446x600`, DPI-scaled, light/dark themes, Windows 11 DWM rounded corners).
- **Dry-run / Live / Demo modes**, with **dry-run** as the default and a session-once confirmation when starting **Live** mode.
- **Voice input** via `sounddevice` (microphone selector in Settings + global `Ctrl+Shift+Space` hotkey).
- **Click-through HD Drop-Orb cursor companion** with 7 visual states (`idle`, `listening`, `thinking`, `working`, `paused`, `error`, `done`), Bezier cursor flight + 12-dot trail, voice-reactive rings, and a floating confirmation pill (`Cancel` / `Now`) only when a risky action needs approval.
- **Safety preserved:** Esc twice within 1 second (or the Stop button) cancels execution immediately; risky commands always pass through `freefall.safety.gate`.

## Run from a checkout

```powershell
# Setup once from the repository root
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[voice]"

# Launch GUI (or double-click Launch-Freefall-UI.bat)
.\.venv\Scripts\pythonw.exe clients\windows\ui\app.py
```

Or via module entry point:

```powershell
.\.venv\Scripts\python.exe -m clients.windows.ui
```

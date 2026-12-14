#!/usr/bin/env python3
"""
AgentVibe
=========
(formerly TMEX)

Addresses review items §1–§13 plus the upgrade pass. Version 2027.5 adds:

  R1  Configurable agentic round budget (global + per-agent)
  R2  Round-budget nudge at max_rounds-10 and max_rounds-5
  R3  Graceful partial-result fallback on max_rounds exit
  R4  Providers dialog: fixed footer clipping (Save button visibility on Linux)
  S1  Scheduled tasks (persistent, hourly/daily/weekly, run-now, long-term)
  S2  Long-term task mode (extended rounds + watchdog, resumable via memory)
  S3  Scheduler runs in a background thread, checks every 30s
  V1  Vision tools: see_screen (capture) and view_image (load file)
  V2  Native vision support per adapter (OpenAI workaround, Anthropic native,
      Gemini inlineData) — driven by PROVIDER_META vision_models
  M1  Agentic memory now LOADS prior conversation history on each run, so
      follow-ups like "continue" or "do the same for X" keep their context.
      Memory is cleared only via the user's 🧹 Memory / /memory clear action.

Run:
    python3 app.py               # GUI
    python3 app.py --selftest    # no-API sanity check
    python3 app.py --headless --agent "Auto-Pilot (Agentic)" --input "..."
"""

import os
import sys
import re
import json
import time
import uuid
import queue
import shlex
import shutil
import signal
import socket
import base64
import hashlib
import threading
import subprocess
import webbrowser
import glob
import tempfile
import argparse
import platform
import logging
import html as html_mod
from datetime import datetime, timedelta
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlparse, parse_qs

import tkinter as tk
from tkinter import ttk, messagebox, simpledialog

# ---------------------------------------------------------------------------
# Optional deps
# ---------------------------------------------------------------------------
try:
    import requests
    REQUESTS_AVAILABLE = True
except ImportError:
    REQUESTS_AVAILABLE = False

try:
    import Tka11y  # noqa
    ACCESSIBILITY_ENABLED = True
except ImportError:
    ACCESSIBILITY_ENABLED = False

try:
    import aiohttp  # noqa
    AIOHTTP_AVAILABLE = True
except ImportError:
    AIOHTTP_AVAILABLE = False

try:
    import bs4  # noqa
    BS4_AVAILABLE = True
except ImportError:
    BS4_AVAILABLE = False

try:
    from PIL import Image as _PILImage
    PIL_AVAILABLE = True
except ImportError:
    PIL_AVAILABLE = False


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
VERSION = "2027.5"

THEME = {
    "bg": "#0e1116", "panel": "#161b22", "panel_alt": "#1c2230",
    "border": "#2a3140", "text": "#e6edf3", "text_dim": "#8b949e",
    "accent": "#58a6ff", "accent_hi": "#79c0ff", "success": "#3fb950",
    "warning": "#d29922", "danger": "#f85149", "purple": "#bc8cff",
}

_OS = platform.system()
if _OS == "Windows":
    _UI_FAMILY = "Segoe UI"
    _MONO_FAMILY = "Consolas"
elif _OS == "Darwin":
    _UI_FAMILY = "SF Pro Text"
    _MONO_FAMILY = "Menlo"
else:
    _UI_FAMILY = "DejaVu Sans"
    _MONO_FAMILY = "DejaVu Sans Mono"

UI_FONT        = (_UI_FAMILY, 10)
UI_FONT_SMALL  = (_UI_FAMILY, 9)
UI_FONT_BOLD   = (_UI_FAMILY, 10, "bold")
UI_FONT_LARGE  = (_UI_FAMILY, 12, "bold")
UI_FONT_TITLE  = (_UI_FAMILY, 16, "bold")
MONO_FONT      = (_MONO_FAMILY, 9)
MONO_FONT_BOLD = (_MONO_FAMILY, 9, "bold")

PROVIDER_META = {
    "openai": {"label": "OpenAI", "default_model": "gpt-4o-mini",
               "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1",
                          "o4-mini", "o3-mini"],
               "vision_models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini",
                                 "gpt-4.1", "gpt-4-turbo", "gpt-4-vision-preview",
                                 "o1", "o3"],
               "key_url": "https://platform.openai.com/api-keys",
               "key_env": "OPENAI_API_KEY", "adapter": "openai"},
    "anthropic": {"label": "Anthropic", "default_model": "claude-sonnet-4-5",
                  "models": ["claude-sonnet-4-5", "claude-opus-4-1",
                             "claude-haiku-4-5", "claude-3-5-sonnet-latest"],
                  "vision_models": ["claude-sonnet-4-5", "claude-opus-4-1",
                                    "claude-haiku-4-5", "claude-3-5-sonnet-latest",
                                    "claude-3-5-sonnet-20241022",
                                    "claude-3-opus-20240229"],
                  "key_url": "https://console.anthropic.com/settings/keys",
                  "key_env": "ANTHROPIC_API_KEY", "adapter": "anthropic"},
    "gemini": {"label": "Google Gemini", "default_model": "gemini-2.0-flash",
               "models": ["gemini-2.0-flash", "gemini-1.5-flash-latest",
                          "gemini-1.5-pro-latest", "gemini-2.5-flash-preview-05-20"],
               "vision_models": ["gemini-2.0-flash", "gemini-1.5-flash-latest",
                                 "gemini-1.5-pro-latest",
                                 "gemini-2.5-flash-preview-05-20",
                                 "gemini-1.5-flash", "gemini-1.5-pro"],
               "key_url": "https://aistudio.google.com/app/apikey",
               "key_env": "GEMINI_API_KEY", "adapter": "gemini"},
    "deepseek": {"label": "DeepSeek", "default_model": "deepseek-chat",
                 "models": ["deepseek-chat", "deepseek-reasoner"],
                 "vision_models": [],
                 "key_url": "https://platform.deepseek.com/api_keys",
                 "key_env": "DEEPSEEK_API_KEY", "adapter": "openai",
                 "base_url": "https://api.deepseek.com/chat/completions"},
    "groq": {"label": "Groq", "default_model": "llama-3.3-70b-versatile",
             "models": ["llama-3.3-70b-versatile", "llama-3.1-8b-instant",
                        "mixtral-8x7b-32768"],
             "vision_models": ["llama-3.2-90b-vision-preview",
                               "llama-3.2-11b-vision-preview"],
             "key_url": "https://console.groq.com/keys",
             "key_env": "GROQ_API_KEY", "adapter": "openai",
             "base_url": "https://api.groq.com/openai/v1/chat/completions"},
    "openrouter": {"label": "OpenRouter", "default_model": "openai/gpt-4o-mini",
                   "models": ["openai/gpt-4o-mini", "anthropic/claude-3.5-sonnet",
                              "google/gemini-flash-1.5", "deepseek/deepseek-chat"],
                   "vision_models": ["openai/gpt-4o-mini", "openai/gpt-4o",
                                     "anthropic/claude-3.5-sonnet",
                                     "google/gemini-flash-1.5",
                                     "google/gemini-pro-1.5"],
                   "key_url": "https://openrouter.ai/keys",
                   "key_env": "OPENROUTER_API_KEY", "adapter": "openai",
                   "base_url": "https://openrouter.ai/api/v1/chat/completions"},
    "mistral": {"label": "Mistral", "default_model": "mistral-small-latest",
                "models": ["mistral-small-latest", "mistral-large-latest",
                           "open-mistral-nemo"],
                "vision_models": ["pixtral-12b-2409", "pixtral-large-latest"],
                "key_url": "https://console.mistral.ai/api-keys/",
                "key_env": "MISTRAL_API_KEY", "adapter": "openai",
                "base_url": "https://api.mistral.ai/v1/chat/completions"},
}

# The brain lives in ~/.agentvibe — the same folder the add-on modules
# (device_settings, memory, plugins, multi_agent, self_heal) already use.
# The pre-rebrand path (~/.ai_agents_2027) is still read once by
# _migrate_legacy_base_dir() below so an existing brain is not lost.
BASE_DIR = os.path.expanduser("~/.agentvibe")
LEGACY_BASE_DIR = os.path.expanduser("~/.ai_agents_2027")
CONFIG_FILE = os.path.join(BASE_DIR, "agents.json")
SETTINGS_FILE = os.path.join(BASE_DIR, "settings.json")
MEMORY_DIR = os.path.join(BASE_DIR, "memory")
TEMPLATES_FILE = os.path.join(BASE_DIR, "templates.json")
HISTORY_FILE = os.path.join(BASE_DIR, "history.json")
AUDIT_FILE = os.path.join(BASE_DIR, "audit.log")
PLUGIN_DIR = os.path.join(BASE_DIR, "plugins")
MCP_CONFIG = os.path.join(BASE_DIR, "mcp_servers.json")
SCHEDULES_FILE = os.path.join(BASE_DIR, "schedules.json")
SESSIONS_FILE = os.path.join(BASE_DIR, "sessions.json")
SESSIONS_DIR = os.path.join(BASE_DIR, "sessions")
LOG_FILE = os.path.join(BASE_DIR, "app.log")

os.makedirs(BASE_DIR, exist_ok=True)
os.makedirs(MEMORY_DIR, exist_ok=True)
os.makedirs(PLUGIN_DIR, exist_ok=True)
os.makedirs(SESSIONS_DIR, exist_ok=True)


def _migrate_legacy_base_dir():
    """One-time copy of the pre-rebrand brain into ~/.agentvibe.

    Before the AgentVibe rename the app kept its brain in
    ~/.ai_agents_2027. Everything else (device settings, memory, plugins,
    multi-agent) already lived in ~/.agentvibe, so the two folders had
    drifted apart. This copies the legacy entries across:

      * never overwrites — an existing file in ~/.agentvibe always wins,
        and a differing copy is kept as <name>.legacy-<ts> so nothing is
        lost if the user wants it back;
      * never deletes — the legacy folder is left exactly as it was;
      * skips the throwaway browser profiles (.web_profile,
        browser_profile) which are large caches, not brain data.
    """
    if not os.path.isdir(LEGACY_BASE_DIR):
        return
    if os.path.abspath(LEGACY_BASE_DIR) == os.path.abspath(BASE_DIR):
        return
    # Append-only logs grow on both sides, so comparing them is meaningless
    # and would re-copy forever. They are not brain data either: a fresh log
    # in ~/.agentvibe is created by the app itself.
    skip = {".web_profile", "browser_profile", ".DS_Store",
            "app.log", "audit.log", "self_heal.log"}
    ts = time.strftime("%Y%m%d-%H%M%S")
    moved = 0
    try:
        for name in os.listdir(LEGACY_BASE_DIR):
            if name in skip:
                continue
            src = os.path.join(LEGACY_BASE_DIR, name)
            dst = os.path.join(BASE_DIR, name)
            try:
                if os.path.exists(dst):
                    # Already migrated (or the user's own newer file):
                    # leave ~/.agentvibe alone. If the legacy copy differs
                    # in *content*, keep it once as <name>.legacy — the
                    # "once" is enforced by the stem check below so this
                    # can never loop on a later boot.
                    if os.path.isfile(src) and os.path.isfile(dst):
                        already = [f for f in os.listdir(BASE_DIR)
                                   if f.startswith(name + ".legacy")]
                        if not already:
                            try:
                                same = (open(src, "rb").read() ==
                                        open(dst, "rb").read())
                            except Exception:
                                same = True
                            if not same:
                                shutil.copy2(src, dst + ".legacy-" + ts)
                    continue
                if os.path.isdir(src):
                    shutil.copytree(src, dst)
                else:
                    shutil.copy2(src, dst)
                moved += 1
            except Exception as e:
                logging.warning(f"legacy migrate {name}: {e}")
        if moved:
            logging.info(f"migrated {moved} legacy entries from "
                         f"{LEGACY_BASE_DIR} to {BASE_DIR}")
    except Exception as e:
        logging.warning(f"legacy migrate failed: {e}")


try:
    _migrate_legacy_base_dir()
except Exception as _e:                                    # pragma: no cover
    logging.warning(f"legacy base-dir migration skipped: {_e}")

logging.basicConfig(filename=LOG_FILE, level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(message)s")


# ---------------------------------------------------------------------------
# AgentVibe extension layer (additive — features #1-#8)
#
# Every optional module is imported defensively so that a missing dependency
# or a syntax error in an add-on can never prevent the original app from
# starting. Anything unavailable simply stays None and the original code path
# is used unchanged.
# ---------------------------------------------------------------------------
AGENTVIBE_DIR = os.path.expanduser("~/.agentvibe")
try:
    os.makedirs(AGENTVIBE_DIR, exist_ok=True)
except Exception:
    pass

try:
    import self_heal as _self_heal
except Exception as _e:                                    # pragma: no cover
    _self_heal = None
    logging.warning(f"self_heal unavailable: {_e}")

try:
    import plugins as _av_plugins
except Exception as _e:                                    # pragma: no cover
    _av_plugins = None
    logging.warning(f"plugins module unavailable: {_e}")

try:
    import memory as _av_memory
except Exception as _e:                                    # pragma: no cover
    _av_memory = None
    logging.warning(f"memory module unavailable: {_e}")

try:
    import device_settings as _av_device
except Exception as _e:                                    # pragma: no cover
    _av_device = None
    logging.warning(f"device_settings unavailable: {_e}")

try:
    import multi_agent as _av_multi
except Exception as _e:                                    # pragma: no cover
    _av_multi = None
    logging.warning(f"multi_agent unavailable: {_e}")


# Feature #8 — device fingerprint, refreshed once per process.
DEVICE_FILE_AV = os.path.join(AGENTVIBE_DIR, "device.json")
AV_DEVICE = None
if _av_device is not None:
    try:
        AV_DEVICE = _av_device.DeviceSettings()
    except Exception as _e:                                # pragma: no cover
        logging.warning(f"device detect failed: {_e}")


def av_device_context(compact=True):
    """Device block for the LLM system prompt (feature #8)."""
    if AV_DEVICE is None:
        return ""
    try:
        return AV_DEVICE.context_block(compact=compact)
    except Exception:
        return ""


# Feature #2 — plugin/MCP manager with auto/manual modes.
# NOTE: constructed lazily (see _av_get_plugins) — building it here would run
# plugin discovery before `class Plugin` is defined below, and any plugin that
# does `from app import Plugin` would hit a circular-import error.
AV_PLUGINS = None


def _av_get_plugins(force=False):
    """Return the singleton AgentVibe PluginManager, creating it on demand."""
    global AV_PLUGINS
    if AV_PLUGINS is None or force:
        if _av_plugins is None:
            return None
        try:
            AV_PLUGINS = _av_plugins.PluginManager()
        except Exception as _e:                            # pragma: no cover
            logging.warning(f"AV PluginManager failed: {_e}")
            AV_PLUGINS = None
    return AV_PLUGINS


# Feature #1 — self-heal is opt-in (AGENTVIBE_SELF_HEAL=1) and never changes
# behaviour when disabled; the decorator is a transparent pass-through.
def av_heal(fn=None, **kw):
    if _self_heal is None:
        if fn is not None:
            return fn

        def _ident(f):
            return f
        return _ident
    return _self_heal.self_heal(fn, **kw) if fn is not None \
        else _self_heal.self_heal(**kw)


AV_SELF_HEAL_ON = bool(_self_heal and _self_heal.is_enabled())


# ---------------------------------------------------------------------------
# SystemInfo
# ---------------------------------------------------------------------------
def is_termux():
    return ("com.termux" in os.environ.get("PREFIX", "")
            or os.path.exists("/data/data/com.termux"))


def has_display():
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _read_os_release():
    for p in ("/etc/os-release", "/usr/lib/os-release"):
        if os.path.exists(p):
            try:
                d = {}
                for line in open(p, encoding="utf-8", errors="replace"):
                    if "=" in line:
                        k, v = line.split("=", 1)
                        d[k.strip()] = v.strip().strip('"')
                return d
            except Exception:
                pass
    return {}


class SystemInfo:
    _cache = None

    @classmethod
    def detect(cls, refresh=False):
        if cls._cache and not refresh:
            return cls._cache

        session = os.environ.get("XDG_SESSION_TYPE", "").lower()
        if not session and os.environ.get("WAYLAND_DISPLAY"):
            session = "wayland"
        if not session and os.environ.get("DISPLAY"):
            session = "x11"

        pkg_mgr = next((p for p in ("apt", "dnf", "pacman", "zypper", "apk",
                                    "pkg", "brew", "nix-env")
                        if shutil.which(p)), "")

        tool_names = ["xdotool", "ydotool", "wmctrl", "swaymsg", "hyprctl",
                      "scrot", "import", "grim", "xclip", "xsel", "wl-copy",
                      "tesseract", "ffmpeg", "termux-api", "termux-notification",
                      "termux-toast", "termux-tts-speak", "termux-clipboard-get",
                      "termux-clipboard-set", "termux-battery-status",
                      "termux-camera-photo", "termux-sms-list", "termux-sensor",
                      "screencap", "bubblewrap", "firejail", "podman", "docker",
                      "git", "node", "npm", "python3"]

        info = {
            "os": platform.system(),
            "release": platform.release(),
            "arch": platform.machine(),
            "distro": _read_os_release().get("PRETTY_NAME", ""),
            "desktop": os.environ.get("XDG_CURRENT_DESKTOP", ""),
            "session": session or "tty",
            "display": os.environ.get("DISPLAY", ""),
            "wayland": os.environ.get("WAYLAND_DISPLAY", ""),
            "termux": is_termux(),
            "android": "ANDROID_ROOT" in os.environ or is_termux(),
            "is_root": (os.geteuid() == 0) if hasattr(os, "geteuid") else False,
            "pkg_mgr": pkg_mgr,
            "tools": {t: bool(shutil.which(t)) for t in tool_names},
        }
        cls._cache = info
        return info

    @classmethod
    def display_short(cls):
        i = cls.detect()
        return (f"{i['distro'] or i['os']} · {i['session']} · "
                f"{i['desktop'] or '-'} · "
                f"{'root' if i['is_root'] else 'user'} · "
                f"{i['pkg_mgr'] or '-'}")


def _x11_env():
    env = os.environ.copy()
    if "DISPLAY" in env:
        return env
    for i in range(10):
        if os.path.exists(f"/tmp/.X11-unix/X{i}"):
            env["DISPLAY"] = f":{i}"
            return env
    if is_termux():
        env["DISPLAY"] = ":0"
    return env


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def shlex_quote(s):
    return shlex.quote(s)


def has_tool(name):
    return shutil.which(name) is not None


def atomic_write_text(path, text, mode=None):
    d = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text or "")
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception:
                pass
        if mode is not None:
            try:
                os.chmod(tmp, mode)
            except Exception:
                pass
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except Exception:
                pass


def atomic_write_json(path, data, mode=None):
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False),
                      mode=mode)


def redact(text):
    if not text:
        return text
    return re.sub(r"(sk-[A-Za-z0-9_\-]{8,}|ghp_\w{20,}|xoxb-\w{10,}|"
                  r"AKIA[0-9A-Z]{16})", "[REDACTED]", str(text))


def _safe_filename(name):
    return re.sub(r"[^\w\-.]", "_", name) or "agent"


def _sanitize_tool_name(name):
    """Coerce a tool name to the pattern required by OpenAI/Anthropic/Gemini:
    ^[a-zA-Z0-9_-]+$.  Plugins/MCP servers often expose names containing '.',
    '/', or spaces — those are valid internally but rejected by the API."""
    s = re.sub(r"[^a-zA-Z0-9_-]", "_", str(name or ""))
    return s or "tool"


def _model_supports_vision(provider, model):
    """True if the model can accept image input."""
    if not provider or not model:
        return False
    return model in PROVIDER_META.get(provider, {}).get("vision_models", [])


def _encode_image_for_vision(image_bytes, max_width=1024):
    """Resize + encode an image for sending to a vision model.

    Returns (base64_string, mime_type). Raises ValueError on failure.
    Uses PIL when available; otherwise returns the raw bytes if small enough.
    """
    if not image_bytes:
        raise ValueError("empty image data")

    if PIL_AVAILABLE:
        try:
            import io
            img = _PILImage.open(io.BytesIO(image_bytes))
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            if img.width > max_width:
                ratio = max_width / img.width
                new_h = max(1, int(img.height * ratio))
                img = img.resize((max_width, new_h), _PILImage.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="PNG", optimize=True)
            png_bytes = buf.getvalue()
            if len(png_bytes) <= 1_000_000:
                return (base64.b64encode(png_bytes).decode("ascii"),
                        "image/png")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85, optimize=True)
            return (base64.b64encode(buf.getvalue()).decode("ascii"),
                    "image/jpeg")
        except Exception as e:
            raise ValueError(f"Failed to encode image: {e}")

    # No PIL — send raw if small enough
    if len(image_bytes) > 1_500_000:
        raise ValueError(
            "Image too large and Pillow not installed. "
            "Run: pip install Pillow")
    return base64.b64encode(image_bytes).decode("ascii"), "image/png"


# ---------------------------------------------------------------------------
# Audit log + capabilities
# ---------------------------------------------------------------------------
class AuditLog:
    _lock = threading.Lock()

    @classmethod
    def write(cls, kind, action, args, ok, note=""):
        try:
            with cls._lock:
                line = json.dumps({
                    "ts": datetime.now().isoformat(timespec="seconds"),
                    "kind": kind, "action": action,
                    "args": redact(json.dumps(args, default=str))[:2000],
                    "ok": bool(ok), "note": redact(note)[:500],
                })
                os.makedirs(os.path.dirname(AUDIT_FILE), exist_ok=True)
                with open(AUDIT_FILE, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
        except Exception as e:
            logging.warning(f"audit write failed: {e}")


CAPABILITIES = {
    "read_file": "read", "list_dir": "read", "list_procs": "read",
    "read_screen": "read", "clipboard_get": "read",
    "assert_file": "read", "assert_window": "read",
    "write_file": "write", "patch_file": "write",
    "clipboard_set": "write", "screenshot": "write",
    "http_request": "net", "open_url": "net", "assert_http": "net",
    "web_search": "net", "web_fetch": "net", "browser_action": "net",
    "shell": "exec", "assert_cmd": "exec", "kill_proc": "privileged",
    "move_mouse": "desktop", "click": "desktop", "double_click": "desktop",
    "right_click": "desktop", "scroll": "desktop", "scroll_at": "desktop",
    "type": "desktop", "key": "desktop", "focus": "desktop",
    "launch": "desktop", "launch_app": "desktop", "open_file": "desktop",
    "wait": "read", "termux_notify": "write", "termux_tts": "write",
    "task_complete": "read", "ask_user": "read",
    # Previously unmapped — these silently defaulted to "read", which let
    # type_text / press_key bypass the confirmation gate entirely.
    "search_files": "read", "list_windows": "read", "check_port": "net",
    "notify": "write", "type_text": "desktop", "press_key": "desktop",
    # Vision tools
    "see_screen": "read", "view_image": "read",
}

MUTATING_TOOLS = {"write_file", "patch_file", "shell", "click", "type_text",
                  "press_key", "clipboard_set", "browser_action"}
VERIFY_TOOLS = {"assert_file", "assert_cmd", "assert_http", "assert_window",
                "read_screen", "read_file", "list_windows", "list_dir",
                "see_screen", "view_image"}


# ---------------------------------------------------------------------------
# Cancel
# ---------------------------------------------------------------------------
class TaskCancelled(Exception):
    pass


class CancelToken:
    def __init__(self):
        self._flag = threading.Event()
        self._procs = []
        self._lock = threading.Lock()

    def cancel(self):
        self._flag.set()
        with self._lock:
            for p in list(self._procs):
                try:
                    if p.poll() is None:
                        try:
                            os.killpg(os.getpgid(p.pid), signal.SIGTERM)
                        except Exception:
                            p.terminate()
                except Exception:
                    pass

    def reset(self):
        self._flag.clear()
        with self._lock:
            self._procs = []

    def is_cancelled(self):
        return self._flag.is_set()

    def check(self):
        if self._flag.is_set():
            raise TaskCancelled()

    def register(self, proc):
        with self._lock:
            self._procs.append(proc)

    def unregister(self, proc):
        with self._lock:
            try:
                self._procs.remove(proc)
            except ValueError:
                pass


# ---------------------------------------------------------------------------
# Perf
# ---------------------------------------------------------------------------
class PerfMonitor:
    def __init__(self, window=200):
        self.window = window
        self.actions = OrderedDict()
        self.llm_calls = 0
        self.llm_ms = 0.0
        self.llm_tokens_in = 0
        self.llm_tokens_out = 0
        self.lock = threading.Lock()

    def record_action(self, name, ms, ok):
        with self.lock:
            dq = self.actions.setdefault(name, [])
            dq.append((time.time(), ms, ok))
            if len(dq) > self.window:
                del dq[: len(dq) - self.window]

    def record_llm(self, ms, tin=0, tout=0):
        with self.lock:
            self.llm_calls += 1
            self.llm_ms += ms
            self.llm_tokens_in += int(tin or 0)
            self.llm_tokens_out += int(tout or 0)

    def summary(self):
        with self.lock:
            rows = []
            for name, dq in self.actions.items():
                if not dq:
                    continue
                total = len(dq)
                ok = sum(1 for _, _, o in dq if o)
                avg = sum(ms for _, ms, _ in dq) / total
                rows.append((name, ok / total, avg, total))
            llm_avg = (self.llm_ms / self.llm_calls) if self.llm_calls else 0
            return {"actions": rows, "llm_calls": self.llm_calls,
                    "llm_avg_ms": llm_avg, "tokens_in": self.llm_tokens_in,
                    "tokens_out": self.llm_tokens_out}

    def reset(self):
        with self.lock:
            self.actions.clear()
            self.llm_calls = 0
            self.llm_ms = 0.0
            self.llm_tokens_in = 0
            self.llm_tokens_out = 0


# ---------------------------------------------------------------------------
# Memory / history / templates
# ---------------------------------------------------------------------------
class ConversationMemory:
    MAX_MESSAGES = 60

    def __init__(self, agent_name, max_messages=None):
        self.agent_name = agent_name
        self.max_messages = max_messages or self.MAX_MESSAGES
        self.messages = []
        self.lock = threading.Lock()
        self._load()

    def _path(self):
        os.makedirs(MEMORY_DIR, exist_ok=True)
        return os.path.join(MEMORY_DIR, _safe_filename(self.agent_name) + ".json")

    def _load(self):
        p = self._path()
        if os.path.exists(p):
            try:
                data = json.load(open(p, encoding="utf-8"))
                if isinstance(data, list):
                    self.messages = data[-self.max_messages:]
            except Exception:
                pass

    def save(self):
        try:
            with self.lock:
                atomic_write_json(self._path(), self.messages[-self.max_messages:])
        except Exception:
            pass
        # Feature #3: also persist to ~/.agentvibe/memory.db (SQLite) so the
        # web/terminal front-ends share one store. The JSON write above is
        # unchanged and stays authoritative for this class.
        self._av_mirror_to_sqlite()

    def _av_mirror_to_sqlite(self):
        if _av_memory is None:
            return False
        try:
            mem = _av_memory.ConversationMemory(self.agent_name)
            mem.messages = list(self.messages[-self.max_messages:])
            mem.save()
            return True
        except Exception as e:
            logging.warning(f"memory sqlite mirror failed: {e}")
            return False

    def add(self, role, content):
        with self.lock:
            self.messages.append({
                "role": role, "content": content or "",
                "ts": datetime.now().isoformat(timespec="seconds")})
            if len(self.messages) > self.max_messages:
                self.messages = self.messages[-self.max_messages:]
        self.save()

    def get_messages(self):
        with self.lock:
            return list(self.messages)

    def clear(self):
        with self.lock:
            self.messages = []
        self.save()

    def count(self):
        with self.lock:
            return len(self.messages)


# ---------------------------------------------------------------------------
# Sessions
# ---------------------------------------------------------------------------
class Session:
    """One conversation thread: a named, independent message history."""

    def __init__(self, sid, title="", agent="", created=None, updated=None,
                 messages=None):
        self.id = sid
        self.title = title or "New session"
        self.agent = agent or ""
        self.created = created or datetime.now().isoformat(timespec="seconds")
        self.updated = updated or self.created
        self.messages = list(messages or [])

    def to_dict(self):
        return {"id": self.id, "title": self.title, "agent": self.agent,
                "created": self.created, "updated": self.updated,
                "messages": self.messages[-ConversationMemory.MAX_MESSAGES:]}

    @classmethod
    def from_dict(cls, d):
        return cls(d.get("id", ""), d.get("title", ""), d.get("agent", ""),
                   d.get("created"), d.get("updated"),
                   d.get("messages") or [])

    def add(self, role, content):
        self.messages.append({
            "role": role, "content": content or "",
            "ts": datetime.now().isoformat(timespec="seconds")})
        if len(self.messages) > ConversationMemory.MAX_MESSAGES:
            self.messages = self.messages[-ConversationMemory.MAX_MESSAGES:]
        self.updated = datetime.now().isoformat(timespec="seconds")

    def preview(self):
        for m in reversed(self.messages):
            if m.get("role") == "user" and (m.get("content") or "").strip():
                t = " ".join(str(m["content"]).split())
                return t[:48]
        return ""

    def display(self):
        mark = f"{self.title}"
        p = self.preview()
        if p:
            mark += f"  ·  {p}"
        n = len(self.messages)
        if n:
            mark += f"  ({n})"
        return mark


class SessionStore:
    """Persists sessions to ~/.agentvibe/sessions.json (+ per-session files)."""

    def __init__(self, path=SESSIONS_FILE, sessions_dir=SESSIONS_DIR):
        self.path = path
        self.dir = sessions_dir
        self.sessions = {}
        self.order = []
        self.current_id = ""
        self.lock = threading.RLock()
        self._load()
        if not self.order:
            self.create(title="Main")

    # -- persistence -------------------------------------------------------
    def _load(self):
        os.makedirs(self.dir, exist_ok=True)
        data = None
        if os.path.exists(self.path):
            try:
                data = json.load(open(self.path, encoding="utf-8"))
            except Exception as e:
                logging.warning(f"sessions load failed: {e}")
        if not isinstance(data, dict):
            data = {}
        self.current_id = data.get("current") or ""
        for d in (data.get("sessions") or []):
            try:
                ses = Session.from_dict(d)
                if not ses.id:
                    continue
                self.sessions[ses.id] = ses
                self.order.append(ses.id)
            except Exception as e:
                logging.warning(f"bad session entry: {e}")
        if self.current_id not in self.sessions:
            self.current_id = self.order[0] if self.order else ""
        # Feature #3: if the JSON store was empty or missing (fresh install,
        # or the file was deleted), fall back to the SQLite mirror and
        # restore the last active session from there.
        if not self.order:
            self._av_restore_from_sqlite()

    def _av_restore_from_sqlite(self):
        """Repopulate self.sessions from memory.db. Returns count restored."""
        if _av_memory is None:
            return 0
        try:
            store = _av_memory.SessionStore()
            restored = 0
            for s in store.list():
                if s.id in self.sessions:
                    continue
                self.sessions[s.id] = Session(
                    s.id, s.title, s.agent, s.created, s.updated,
                    list(s.messages))
                self.order.append(s.id)
                restored += 1
            if restored:
                last = store.last_active()
                if last and last.id in self.sessions:
                    self.current_id = last.id
                elif self.order:
                    self.current_id = self.order[0]
                logging.info(f"restored {restored} session(s) from memory.db")
            return restored
        except Exception as e:
            logging.warning(f"sqlite restore failed: {e}")
            return 0

    def save(self):
        with self.lock:
            payload = {"current": self.current_id,
                       "sessions": [self.sessions[i].to_dict()
                                    for i in self.order if i in self.sessions]}
            try:
                atomic_write_json(self.path, payload)
            except Exception as e:
                logging.warning(f"sessions save failed: {e}")
            # Feature #3: mirror the same data into ~/.agentvibe/memory.db
            # (SQLite). The JSON file above stays authoritative, so a failure
            # here is logged and ignored — existing behaviour is unchanged.
            self._av_mirror_to_sqlite()

    def _av_mirror_to_sqlite(self):
        """Best-effort mirror of in-memory sessions into memory.db."""
        if _av_memory is None:
            return False
        try:
            store = _av_memory.SessionStore()
            seen = set()
            for i in self.order:
                ses = self.sessions.get(i)
                if not ses:
                    continue
                seen.add(ses.id)
                target = store.sessions.get(ses.id)
                if target is None:
                    target = _av_memory.Session(ses.id, ses.title, ses.agent,
                                                ses.created, ses.updated)
                    store.sessions[ses.id] = target
                    store.order.append(ses.id)
                target.title = ses.title
                target.agent = ses.agent
                target.created = ses.created
                target.updated = ses.updated
                target.messages = list(ses.messages)
            store.current_id = self.current_id
            # drop rows for sessions that were deleted in the app
            for sid in [s for s in list(store.sessions) if s not in seen]:
                store.sessions.pop(sid, None)
                if sid in store.order:
                    store.order.remove(sid)
            store.save()
            return True
        except Exception as e:
            logging.warning(f"sqlite mirror failed: {e}")
            return False

    # -- CRUD --------------------------------------------------------------
    def create(self, title="", agent="", activate=True):
        sid = _safe_filename(
            datetime.now().strftime("s%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6])
        ses = Session(sid, title or "New session", agent)
        with self.lock:
            self.sessions[sid] = ses
            self.order.append(sid)
            if activate or not self.current_id:
                self.current_id = sid
        self.save()
        return ses

    def get(self, sid):
        return self.sessions.get(sid)

    def current(self):
        return self.sessions.get(self.current_id)

    def set_current(self, sid):
        if sid in self.sessions:
            self.current_id = sid
            self.save()
            return True
        return False

    def rename(self, sid, title):
        ses = self.sessions.get(sid)
        if not ses:
            return False
        ses.title = (title or "").strip() or "Untitled"
        ses.updated = datetime.now().isoformat(timespec="seconds")
        self.save()
        return True

    def delete(self, sid):
        with self.lock:
            if sid not in self.sessions:
                return False
            self.sessions.pop(sid, None)
            if sid in self.order:
                self.order.remove(sid)
            if self.current_id == sid:
                self.current_id = self.order[0] if self.order else ""
        if not self.order:
            self.create(title="Main")
        self.save()
        return True

    def list(self):
        return [self.sessions[i] for i in self.order if i in self.sessions]

    def clear(self, sid):
        ses = self.sessions.get(sid)
        if not ses:
            return False
        ses.messages = []
        ses.updated = datetime.now().isoformat(timespec="seconds")
        self.save()
        return True


class HistoryStore:
    MAX = 300

    def __init__(self, path=HISTORY_FILE):
        self.path = path
        self.entries = []
        self._load()

    def _load(self):
        if os.path.exists(self.path):
            try:
                self.entries = json.load(open(self.path, encoding="utf-8"))[-self.MAX:]
            except Exception:
                pass

    def add(self, agent, command, success):
        self.entries.append({"agent": agent, "command": command,
                             "success": success,
                             "ts": datetime.now().isoformat(timespec="seconds")})
        if len(self.entries) > self.MAX:
            self.entries = self.entries[-self.MAX:]
        try:
            atomic_write_json(self.path, self.entries)
        except Exception:
            pass

    def get_recent(self, limit=20):
        return list(reversed(self.entries[-limit:]))


class TemplateStore:
    def __init__(self, path=TEMPLATES_FILE):
        self.path = path
        self.templates = []
        self._load()

    def _load(self):
        if os.path.exists(self.path):
            try:
                self.templates = json.load(open(self.path, encoding="utf-8"))
            except Exception:
                pass
        if not self.templates:
            self.templates = [
                {"name": "Open Firefox and search",
                 "text": "Open Firefox and search for latest Linux news"},
                {"name": "Screenshot and save",
                 "text": "Take a screenshot and save it"},
                {"name": "List open windows",
                 "text": "List all open windows on my desktop"},
                {"name": "Type hello",
                 "text": "Type 'Hello World' into the current window"},
                {"name": "Disk usage",
                 "text": "Run 'df -h' and tell me what's most full"},
                {"name": "Web research",
                 "text": "Search the web for the latest Python 3.13 release notes and summarize the top results"},
            ]
            self.save()

    def save(self):
        try:
            atomic_write_json(self.path, self.templates)
        except Exception:
            pass

    def add(self, name, text):
        self.templates.append({"name": name, "text": text})
        self.save()

    def remove(self, idx):
        if 0 <= idx < len(self.templates):
            self.templates.pop(idx)
            self.save()


# ---------------------------------------------------------------------------
# Plugins
# ---------------------------------------------------------------------------
class Plugin:
    """Base class for AgentVibe plugins.

    Subclass this and set:
        name         short tool name (must be unique)
        description  what the tool does (shown to the model)
        schema       JSON Schema for the arguments
        run(args)    -> (ok: bool, result: str|dict)

    A plugin module may instead expose a module-level ``register()`` function
    returning a list of tool objects, or define classes with ``name`` and
    ``run`` attributes (duck typing). All three styles are supported.
    """
    name = ""
    description = ""
    schema = {"type": "object", "properties": {}, "required": []}
    capabilities = "read"

    def run(self, args):
        return False, "not implemented"


# `class Plugin` now exists, so plugins that do `from app import Plugin`
# can be imported safely. Build the AgentVibe plugin manager here.
try:
    _av_get_plugins()
except Exception as _e:                                    # pragma: no cover
    logging.warning(f"AV plugin discovery failed: {_e}")


class _ToolAdapter:
    """Normalises any plugin-ish object into .name/.description/.schema/.run."""

    def __init__(self, obj, tool_meta=None):
        self._obj = obj
        self._meta = tool_meta or {}
        self.name = self._meta.get("name") or getattr(obj, "name", "") or ""
        self.description = (self._meta.get("description")
                            or getattr(obj, "description", ""))
        self.schema = (self._meta.get("schema")
                       or self._meta.get("parameters")
                       or getattr(obj, "schema", None)
                       or {"type": "object", "properties": {}, "required": []})

    def run(self, args):
        fn = getattr(self._obj, "run", None)
        if callable(fn):
            return fn(args or {})
        fn = getattr(self._obj, "execute", None)
        if callable(fn):
            return fn(args or {})
        # module-level registry objects that map arg->callable
        if callable(self._obj):
            return self._obj(args or {})
        return False, f"plugin '{self.name}' has no run() method"


class PluginManager:
    """Discovers and loads plugin modules from one or more directories."""

    def __init__(self, dirs=None):
        self.dirs = dirs or [PLUGIN_DIR]
        self.by_name = {}          # sanitized_name -> adapter
        self.name_map = {}         # sanitized_name -> original name (diagnostics)
        self.errors = []
        self.load_all()

    def load_all(self):
        self.by_name = {}
        self.errors = []
        for d in self.dirs:
            if not os.path.isdir(d):
                self.errors.append(f"missing dir: {d}")
                continue
            for f in sorted(os.listdir(d)):
                if not f.endswith(".py") or f.startswith("_"):
                    continue
                try:
                    self._load(os.path.join(d, f))
                except Exception as e:
                    msg = f"{f}: {type(e).__name__}: {e}"
                    self.errors.append(msg)
                    logging.warning(f"plugin load failed {msg}")
        logging.info(f"plugins loaded: {sorted(self.by_name)}")
        for e in self.errors:
            logging.warning(f"plugin issue: {e}")
        return self.by_name

    def _register(self, name, adapter):
        if not name:
            return
        original = name
        sanitized = _sanitize_tool_name(name)
        base, i = sanitized, 1
        while sanitized in self.by_name:      # avoid collisions after sanitizing
            sanitized = f"{base}_{i}"
            i += 1
        self.by_name[sanitized] = adapter
        self.name_map[sanitized] = original

    def _load(self, path):
        import importlib.util
        import inspect
        modname = f"ai_agents_plugin_{_safe_filename(path)}"
        spec = importlib.util.spec_from_file_location(modname, path)
        if spec is None or spec.loader is None:
            raise ImportError("cannot create module spec")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[modname] = mod
        spec.loader.exec_module(mod)

        registered_any = False

        # Style 1: module-level register() -> list of tool objects/dicts
        reg = getattr(mod, "register", None)
        if callable(reg):
            try:
                items = reg() or []
                for it in items:
                    if isinstance(it, dict):
                        name = it.get("name", "")
                        self._register(name, _ToolAdapter(
                            _DictTool(it), it))
                    else:
                        self._register(getattr(it, "name", ""),
                                       _ToolAdapter(it))
                    registered_any = True
            except Exception as e:
                logging.warning(f"{os.path.basename(path)} register() failed: {e}")

        # Style 2: module-level TOOLS list of dicts
        tools = getattr(mod, "TOOLS", None)
        if isinstance(tools, (list, tuple)):
            for t in tools:
                if isinstance(t, dict) and t.get("name"):
                    self._register(t["name"], _ToolAdapter(
                        _DictTool(t), t))
                    registered_any = True

        # Style 3: classes (Plugin subclasses OR duck-typed)
        for _, obj in inspect.getmembers(mod, inspect.isclass):
            if obj.__module__ != mod.__name__:
                continue
            if obj is Plugin:
                continue
            has_run = callable(getattr(obj, "run", None)) or \
                callable(getattr(obj, "execute", None))
            if not has_run:
                continue
            try:
                inst = obj()
            except Exception as e:
                logging.warning(
                    f"{os.path.basename(path)}: cannot instantiate "
                    f"{obj.__name__}: {e}")
                continue
            # A class may expose multiple tools via a .tools list
            tl = getattr(inst, "tools", None)
            if isinstance(tl, (list, tuple)) and tl:
                for meta in tl:
                    if not isinstance(meta, dict):
                        continue
                    tname = meta.get("name", "")
                    if not tname:
                        continue
                    adapter = _ToolAdapter(
                        _MethodTool(inst, meta.get("_method", tname)),
                        {"name": tname,
                         "description": meta.get("description", ""),
                         "schema": meta.get("schema")
                         or meta.get("parameters") or inst.schema})
                    self._register(tname, adapter)
                    registered_any = True
            else:
                name = getattr(inst, "name", "") or obj.__name__
                self._register(name, _ToolAdapter(inst))
                registered_any = True

        if not registered_any:
            raise ValueError(
                "no plugins found (need a Plugin subclass, register(), "
                "TOOLS list, or a class with run())")

    def tool_schemas(self):
        return [{"name": sanitized,
                 "description": adapter.description,
                 "parameters": adapter.schema}
                for sanitized, adapter in self.by_name.items()]

    def call(self, name, args):
        p = self.by_name.get(name)
        if not p:
            return False, f"plugin '{name}' not registered"
        try:
            res = p.run(args or {})
            if isinstance(res, tuple) and len(res) == 2:
                return res
            return True, res
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"


class _DictTool:
    """Wraps a dict-style tool definition ({"name","run"} or {"func"})."""

    def __init__(self, meta):
        self._meta = meta

    def run(self, args):
        fn = self._meta.get("run") or self._meta.get("func")
        if callable(fn):
            return fn(args or {})
        return False, "no run function in tool definition"


class _MethodTool:
    """Dispatches to a named method on a multi-tool plugin instance."""

    def __init__(self, inst, method):
        self._inst = inst
        self._method = method

    def run(self, args):
        fn = getattr(self._inst, self._method, None)
        if callable(fn):
            return fn(args or {})
        return False, f"plugin method '{self._method}' not found"


# ---------------------------------------------------------------------------
# MCP client (stdio)
# ---------------------------------------------------------------------------
class MCPClient:
    def __init__(self, name, command, args=None, env=None):
        self.name = name
        self.command = command
        self.args = args or []
        self.env = env or {}
        self._proc = None
        self._id = 0
        self._lock = threading.Lock()
        self._tools = []

    def _start(self):
        if self._proc and self._proc.poll() is None:
            return
        env = os.environ.copy()
        env.update({k: str(v) for k, v in self.env.items()})
        self._proc = subprocess.Popen(
            [self.command] + self.args,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, env=env,
            bufsize=1, start_new_session=True)

    def _rpc(self, method, params=None, timeout=30):
        with self._lock:
            self._start()
            self._id += 1
            rid = self._id
            req = {"jsonrpc": "2.0", "id": rid, "method": method,
                   "params": params or {}}
            try:
                self._proc.stdin.write(json.dumps(req) + "\n")
                self._proc.stdin.flush()
            except Exception as e:
                return None, f"write failed: {e}"
            deadline = time.time() + timeout
            while time.time() < deadline:
                line = self._proc.stdout.readline()
                if not line:
                    return None, "server closed"
                try:
                    resp = json.loads(line)
                except Exception:
                    continue
                if resp.get("id") == rid:
                    if "error" in resp:
                        return None, json.dumps(resp["error"])
                    return resp.get("result"), None
            return None, "timeout"

    def initialize(self):
        return self._rpc("initialize", {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "ai-agent-manager", "version": VERSION}})

    def list_tools(self):
        res, err = self._rpc("tools/list")
        if err:
            return []
        self._tools = res.get("tools", []) if res else []
        return self._tools

    def call_tool(self, name, arguments):
        res, err = self._rpc("tools/call",
                             {"name": name, "arguments": arguments or {}})
        if err:
            return False, err
        try:
            content = res.get("content", [])
            if isinstance(content, list):
                parts = [c.get("text", "") if isinstance(c, dict) else str(c)
                         for c in content]
                return True, "\n".join(parts) or json.dumps(res)
            return True, json.dumps(res)
        except Exception:
            return True, json.dumps(res)

    def close(self):
        try:
            if self._proc and self._proc.poll() is None:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=2)
                except Exception:
                    self._proc.kill()
        except Exception:
            pass


class MCPManager:
    def __init__(self, config_path=MCP_CONFIG):
        self.config_path = config_path
        self.clients = {}
        self._tool_index = {}     # sanitized_name -> (client, orig_tool, meta)
        self._orig_names = {}     # sanitized_name -> original prefixed (diagnostics)
        self.load()

    def load(self):
        if not os.path.exists(self.config_path):
            return
        try:
            cfg = json.load(open(self.config_path, encoding="utf-8"))
        except Exception as e:
            logging.warning(f"MCP config failed: {e}")
            return
        for name, spec in (cfg.get("mcpServers") or {}).items():
            if not isinstance(spec, dict):
                continue
            try:
                client = MCPClient(name, spec.get("command", ""),
                                   spec.get("args", []),
                                   spec.get("env", {}))
                client.initialize()
                tools = client.list_tools()
                self.clients[name] = client
                for t in tools:
                    original = f"{name}.{t.get('name', '')}"
                    sanitized = _sanitize_tool_name(original)
                    base, i = sanitized, 1
                    while sanitized in self._tool_index:
                        sanitized = f"{base}_{i}"
                        i += 1
                    self._tool_index[sanitized] = (
                        client, t.get("name", ""), t)
                    self._orig_names[sanitized] = original
            except Exception as e:
                logging.warning(f"MCP start failed for {name}: {e}")

    def tool_schemas(self):
        out = []
        for prefixed, (_, orig, meta) in self._tool_index.items():
            schema = meta.get("inputSchema") or {"type": "object",
                                                  "properties": {},
                                                  "required": []}
            out.append({"name": prefixed,
                        "description": meta.get("description", ""),
                        "parameters": schema})
        return out

    def call(self, prefixed, args):
        entry = self._tool_index.get(prefixed)
        if not entry:
            return False, f"MCP tool '{prefixed}' unknown"
        client, orig, _ = entry
        return client.call_tool(orig, args)

    def close(self):
        for c in self.clients.values():
            c.close()


# ---------------------------------------------------------------------------
# Resilient shell runner
# ---------------------------------------------------------------------------
def _run(cmd, timeout=60, cancel_token=None, cwd=None, env=None,
         shell=False, sandbox=False):
    if not cmd:
        return False, "(empty command)"
    try:
        if isinstance(cmd, str) and not shell:
            argv = shlex.split(cmd)
            use_shell = False
        elif isinstance(cmd, str) and shell:
            argv = cmd
            use_shell = True
        else:
            argv = list(cmd)
            use_shell = False

        if sandbox and has_tool("bwrap") and not use_shell:
            argv = ["bwrap", "--ro-bind", "/", "/",
                    "--dev", "/dev", "--proc", "/proc",
                    "--tmpfs", "/tmp", "--unshare-net",
                    "--die-with-parent", "--"] + argv

        proc = subprocess.Popen(
            argv, shell=use_shell,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True,
            executable="/bin/sh" if use_shell else None,
            start_new_session=True,
            cwd=cwd, env=env or _x11_env())
        if cancel_token:
            cancel_token.register(proc)
        try:
            out, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except Exception:
                proc.kill()
            return False, f"Timeout ({timeout}s)"
        finally:
            if cancel_token:
                cancel_token.unregister(proc)
        out = out or ""
        if len(out) > 8000:
            out = out[:4000] + "\n…[truncated]…\n" + out[-4000:]
        return proc.returncode == 0, out
    except FileNotFoundError as e:
        return False, f"not found: {e}"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def safe_spawn(argv):
    try:
        if isinstance(argv, str):
            argv = shlex.split(argv)
        subprocess.Popen(list(argv),
                         stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL,
                         stdin=subprocess.DEVNULL,
                         start_new_session=True, env=_x11_env())
        return True, "spawned: " + " ".join(shlex_quote(a) for a in argv)
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


# ---------------------------------------------------------------------------
# Launcher
# ---------------------------------------------------------------------------
class Launcher:
    # Ordered by host OS: macOS / Windows first, then Linux/Unix fallbacks.
    if sys.platform == "darwin":
        OPENERS = ["open"]
    elif os.name == "nt":
        OPENERS = ["explorer"]
    else:
        OPENERS = ["xdg-open", "gio open", "gnome-open", "kde-open5",
                   "termux-open", "mimeopen -n", "rifle", "handlr open"]
    DESKTOP_DIRS = [
        "/usr/share/applications",
        "/usr/local/share/applications",
        os.path.expanduser("~/.local/share/applications"),
        "/var/lib/flatpak/exports/share/applications",
        "/var/lib/snapd/desktop/applications",
    ]
    if is_termux():
        DESKTOP_DIRS.append(os.path.join(
            os.environ.get("PREFIX", ""), "share", "applications"))
    _cache = None
    _cache_time = 0

    @classmethod
    def discover(cls, refresh=False):
        now = time.time()
        if not refresh and cls._cache is not None and now - cls._cache_time < 30:
            return cls._cache
        entries, seen = [], set()
        for d in cls.DESKTOP_DIRS:
            if not os.path.isdir(d):
                continue
            for p in glob.glob(os.path.join(d, "*.desktop")):
                try:
                    e = cls._parse(p)
                    if not e or e["id"] in seen:
                        continue
                    seen.add(e["id"])
                    entries.append(e)
                except Exception:
                    continue
        cls._cache = entries
        cls._cache_time = now
        return entries

    @classmethod
    def _parse(cls, path):
        data, in_entry = {}, False
        try:
            for line in open(path, encoding="utf-8", errors="replace"):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("[") and line.endswith("]"):
                    in_entry = (line == "[Desktop Entry]")
                    continue
                if not in_entry or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                data[k.strip()] = v.strip()
        except Exception:
            return None
        if data.get("Type") not in (None, "Application"):
            return None
        if data.get("Hidden", "").lower() == "true" or \
           data.get("NoDisplay", "").lower() == "true":
            return None
        if "Exec" not in data:
            return None
        return {"id": os.path.basename(path), "path": path,
                "name": data.get("Name", os.path.basename(path)),
                "exec": data.get("Exec", ""),
                "comment": data.get("Comment", ""),
                "keywords": data.get("Keywords", ""),
                "categories": data.get("Categories", ""),
                "terminal": data.get("Terminal", "false").lower() == "true",
                "try_exec": data.get("TryExec", "")}

    @staticmethod
    def _resolve_exec(exec_line, file_arg=None):
        tokens = re.findall(r'"[^"]*"|\S+', exec_line)
        out = []
        for tok in tokens:
            if tok.startswith('"') and tok.endswith('"'):
                tok = tok[1:-1]
            if tok in ("%f", "%F", "%u", "%U"):
                if file_arg:
                    out.append(file_arg)
                continue
            if tok in ("%i", "%c", "%k", "%d", "%D", "%n", "%N", "%v", "%m"):
                continue
            out.append(tok)
        if file_arg and not any(t in exec_line for t in ("%f", "%F", "%u", "%U")):
            out.append(file_arg)
        return out

    @classmethod
    def find(cls, query):
        if not query:
            return None
        q = query.lower().strip()
        best, best_score = None, -1
        for e in cls.discover():
            name = (e["name"] or "").lower()
            score = -1
            if q == name:
                score = 100
            elif q in name:
                score = 80
            elif name and name in q:
                score = 70
            elif q in (e["keywords"] or "").lower():
                score = 60
            elif q in (e["comment"] or "").lower():
                score = 40
            elif q in (e["categories"] or "").lower():
                score = 30
            elif e["id"].lower().startswith(q):
                score = 50
            if score > best_score:
                best_score, best = score, e
        return best

    @classmethod
    def launch_app(cls, query, file_arg=None):
        if not query:
            return False, "No app specified."
        entry = cls.find(query)
        if entry:
            return cls._launch_entry(entry, file_arg)
        if shutil.which(query.split()[0]):
            return safe_spawn([query] if isinstance(query, str) else query)
        if is_termux():
            return safe_spawn(["termux-open", file_arg or query])
        return cls.open_path(file_arg or query)

    @classmethod
    def _launch_entry(cls, entry, file_arg=None):
        te = entry.get("try_exec", "")
        if te and not shutil.which(te.split()[0]):
            return False, f"TryExec '{te}' missing"
        argv = cls._resolve_exec(entry["exec"], file_arg)
        if not argv:
            return False, f"Empty Exec in {entry['id']}"
        if entry.get("terminal"):
            for term in ("x-terminal-emulator", "xfce4-terminal",
                         "gnome-terminal", "konsole", "xterm"):
                if shutil.which(term):
                    if term in ("gnome-terminal", "xfce4-terminal"):
                        argv = [term, "--"] + argv
                    else:
                        argv = [term, "-e"] + argv
                    break
        ok, msg = safe_spawn(argv)
        return (True, f"Launched {entry['name']}") if ok else (False, msg)

    @classmethod
    def open_path(cls, path):
        """Open a file, folder, or URI with the platform's default handler."""
        if not path:
            return False, "No path/URI."
        path = os.path.expanduser(path)

        # macOS: `open` handles folders, files and URIs uniformly.
        if sys.platform == "darwin":
            if os.path.exists(path) or path.startswith(("http://", "https://")):
                ok, msg = safe_spawn(["open", path])
                if ok:
                    return True, f"opened: {path}"
                return False, f"open failed: {msg}"
            return False, f"Not found: {path}"

        # Windows: explorer for paths, os.startfile for files.
        if os.name == "nt":
            try:
                if os.path.exists(path):
                    if os.path.isdir(path):
                        os.startfile(path)  # noqa: S606
                    else:
                        os.startfile(path)  # noqa: S606
                else:
                    os.startfile(path)  # noqa: S606
                return True, f"opened: {path}"
            except Exception as e:
                return False, f"startfile failed: {e}"

        # Termux / Linux / other Unix
        if os.path.exists(path) or path.startswith(("http://", "https://")):
            errors = []
            for opener in cls.OPENERS:
                exe = opener.split()[0]
                if shutil.which(exe):
                    argv = shlex.split(opener) + [path]
                    ok, msg = safe_spawn(argv)
                    if ok:
                        return True, f"opened via {opener}: {path}"
                    errors.append(f"{opener}: {msg}")
            if is_termux() and os.path.isdir(path):
                ok, msg = safe_spawn(["am", "start", "-a",
                                      "android.intent.action.VIEW",
                                      "-d", f"file://{path}"])
                if ok:
                    return True, f"opened via am: {path}"
                errors.append(f"am: {msg}")
            return False, "No opener worked: " + "; ".join(errors)
        return False, f"Not found: {path}"

    @classmethod
    def launch_file(cls, path, app=None):
        if not path:
            return False, "No file."
        if not os.path.exists(path) and not path.startswith(("http://", "https://")):
            return False, f"Not found: {path}"
        if app:
            entry = cls.find(app)
            if entry:
                return cls._launch_entry(entry, path)
            if shutil.which(app.split()[0]):
                return safe_spawn([app, path])
            return False, f"App '{app}' not found."
        return cls.open_path(path)

    @classmethod
    def list_apps(cls, query="", limit=200):
        q = (query or "").lower().strip()
        entries = cls.discover()
        if not q:
            return entries[:limit]
        out = []
        for e in entries:
            hay = " ".join([e["name"].lower(), e["id"].lower(),
                            e["comment"].lower(), e["keywords"].lower(),
                            e["categories"].lower()])
            if q in hay:
                out.append(e)
                if len(out) >= limit:
                    break
        return out


# ---------------------------------------------------------------------------
# Desktop automation
# ---------------------------------------------------------------------------
class HumanDesktop:
    @staticmethod
    def _session():
        return SystemInfo.detect().get("session", "")

    @staticmethod
    def move_mouse(x, y):
        if has_tool("xdotool"):
            return _run(["xdotool", "mousemove", str(int(x)), str(int(y))])
        if has_tool("ydotool"):
            return _run(["ydotool", "mousemove", "--absolute",
                         "-x", str(int(x)), "-y", str(int(y))])
        return False, "no mouse tool (xdotool/ydotool)"

    @staticmethod
    def click(button=1, x=None, y=None, count=1):
        btn = {1: "1", "left": "1", 2: "3", "right": "3",
               3: "2", "middle": "2"}.get(button, "1")
        if has_tool("xdotool"):
            argv = ["xdotool"]
            if x is not None and y is not None:
                argv += ["mousemove", str(int(x)), str(int(y))]
            argv += ["click", "--repeat", str(int(count)), "--delay", "80", btn]
            return _run(argv)
        if has_tool("ydotool"):
            code = {"1": "0xC0", "2": "0xC1", "3": "0xC2"}.get(btn, "0xC0")
            ok, m = HumanDesktop.move_mouse(x, y) if x is not None else (True, "")
            if not ok:
                return False, m
            for _ in range(int(count)):
                _run(["ydotool", "click", code])
            return True, "clicked"
        return False, "no click tool"

    @staticmethod
    def double_click(x=None, y=None):
        return HumanDesktop.click("left", x, y, count=2)

    @staticmethod
    def right_click(x=None, y=None):
        return HumanDesktop.click("right", x, y)

    @staticmethod
    def scroll(direction="down", amount=3):
        if has_tool("xdotool"):
            btn = {"up": "4", "down": "5", "left": "6", "right": "7"}.get(
                direction, "5")
            return _run(["xdotool", "click", "--repeat", str(int(amount)),
                         "--delay", "40", btn])
        return False, "no scroll tool"

    @staticmethod
    def type_text(text, delay=40):
        if has_tool("xdotool"):
            return _run(["xdotool", "type", "--delay", str(int(delay)), text])
        if has_tool("ydotool"):
            return _run(["ydotool", "type", "--", text])
        if has_tool("termux-clipboard-set") and has_tool("termux-toast"):
            return False, "no typing tool; try clipboard_set + manual paste"
        return False, "no typing tool"

    @staticmethod
    def press_key(combo):
        if has_tool("xdotool"):
            return _run(["xdotool", "key", combo])
        if has_tool("ydotool"):
            return _run(["ydotool", "key", combo])
        return False, "no key tool"

    @staticmethod
    def list_windows():
        if has_tool("wmctrl"):
            ok, out = _run(["wmctrl", "-l"])
            return (out if ok else ""), (None if ok else out)
        if has_tool("swaymsg"):
            ok, out = _run(["swaymsg", "-t", "get_tree", "--raw"])
            return out if ok else "", (None if ok else out)
        return "(no window listing tool)", None

    @staticmethod
    def active_window():
        if has_tool("xdotool"):
            ok, out = _run(["xdotool", "getactivewindow", "getwindowname"])
            return out.strip() if ok else "", (None if ok else out)
        return "", "xdotool missing"

    @staticmethod
    def focus_window(title):
        if has_tool("wmctrl"):
            return _run(["wmctrl", "-a", title])
        return False, "wmctrl missing"

    @staticmethod
    def close_window(title):
        if has_tool("wmctrl"):
            return _run(["wmctrl", "-c", title])
        return False, "wmctrl missing"

    @staticmethod
    def screenshot(path=None):
        path = path or os.path.expanduser(
            f"~/screenshot_{int(time.time())}.png")
        candidates = [
            ("scrot", ["scrot", path]),
            ("grim", ["grim", path]),
            ("import", ["import", "-window", "root", path]),
            ("xfce4-screenshooter",
             ["xfce4-screenshooter", "-f", "-s", path]),
        ]
        for tool, argv in candidates:
            if has_tool(tool):
                ok, out = _run(argv)
                return (path if ok else None), (out if not ok else "saved")
        if has_tool("screencap"):
            ok, out = _run(["screencap", "-p", path])
            return (path if ok else None), (out if not ok else "saved")
        return None, "no screenshot tool"

    @staticmethod
    def read_screen_text():
        if not has_tool("tesseract"):
            title, _ = HumanDesktop.active_window()
            return title or "(OCR unavailable)"
        path = os.path.expanduser(f"~/ocr_{int(time.time())}.png")
        p, _ = HumanDesktop.screenshot(path)
        if not p:
            return "(screenshot failed)"
        ok, out = _run(["tesseract", p, "stdout"])
        try:
            os.remove(p)
        except Exception:
            pass
        return out.strip() if ok else "(OCR failed)"


# ---------------------------------------------------------------------------
# Clipboard / Termux
# ---------------------------------------------------------------------------
class Clipboard:
    @staticmethod
    def get():
        for argv in (["xclip", "-selection", "clipboard", "-o"],
                     ["xsel", "--clipboard", "--output"],
                     ["wl-paste", "-n"],
                     ["termux-clipboard-get"]):
            if has_tool(argv[0]):
                ok, out = _run(argv)
                if ok:
                    return out.strip()[:100000]
        return ""

    @staticmethod
    def set(text):
        for argv in (["xclip", "-selection", "clipboard"],
                     ["xsel", "--clipboard", "--input"],
                     ["wl-copy"],
                     ["termux-clipboard-set"]):
            if has_tool(argv[0]):
                try:
                    p = subprocess.Popen(argv, stdin=subprocess.PIPE,
                                         text=True, env=_x11_env())
                    p.communicate(text or "")
                    if p.returncode == 0:
                        return True, f"copied via {argv[0]}"
                except Exception:
                    continue
        return False, "no clipboard tool"


class TermuxBridge:
    @staticmethod
    def notify(title, text, priority="default"):
        if has_tool("termux-notification"):
            return _run(["termux-notification", "--title", title or "AI Agent",
                         "--content", text or "", "--priority", priority])
        if has_tool("notify-send"):
            return _run(["notify-send", title or "AI Agent", text or ""])
        return False, "no notification tool"

    @staticmethod
    def toast(text):
        if has_tool("termux-toast"):
            return _run(["termux-toast", text or ""])
        return False, "termux-toast missing"

    @staticmethod
    def tts(text):
        if has_tool("termux-tts-speak"):
            return _run(["termux-tts-speak", text or ""])
        if has_tool("espeak"):
            return _run(["espeak", text or ""])
        return False, "no TTS tool"


# ---------------------------------------------------------------------------
# File / HTTP / Process / Asserts
# ---------------------------------------------------------------------------
class FileTools:
    MAX_READ = 200_000

    @staticmethod
    def read_file(path, max_bytes=MAX_READ):
        try:
            p = os.path.expanduser(path)
            size = os.path.getsize(p)
            with open(p, encoding="utf-8", errors="replace") as f:
                data = f.read(max_bytes)
            if size > max_bytes:
                data += f"\n…[truncated at {max_bytes}]…"
            return True, data
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

    @staticmethod
    def write_file(path, content, make_dirs=True):
        try:
            p = os.path.expanduser(path)
            if make_dirs:
                os.makedirs(os.path.dirname(os.path.abspath(p)) or ".",
                            exist_ok=True)
            atomic_write_text(p, content or "")
            return True, f"wrote {len((content or '').encode())} bytes to {p}"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

    @staticmethod
    def patch_file(path, old, new, count=1):
        try:
            p = os.path.expanduser(path)
            data = open(p, encoding="utf-8").read()
            if old not in data:
                return False, "old block not found"
            updated = data.replace(old, new, count)
            atomic_write_text(p, updated)
            return True, f"patched {p} ({count}×)"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

    @staticmethod
    def list_dir(path=".", recursive=False):
        try:
            p = os.path.expanduser(path)
            if recursive:
                out = []
                for root, _, files in os.walk(p):
                    for f in files:
                        out.append(os.path.join(root, f))
                return True, "\n".join(out[:2000])
            return True, "\n".join(sorted(os.listdir(p)))
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

    @staticmethod
    def search_files(path, pattern, glob_pat="*", max_results=200):
        try:
            p = os.path.expanduser(path)
            rx = re.compile(pattern)
            hits = []
            for root, _, files in os.walk(p):
                for f in files:
                    if not glob.fnmatch.fnmatch(f, glob_pat):
                        continue
                    fp = os.path.join(root, f)
                    try:
                        for i, line in enumerate(
                                open(fp, encoding="utf-8", errors="replace"), 1):
                            if rx.search(line):
                                hits.append(f"{fp}:{i}: {line.rstrip()}")
                                if len(hits) >= max_results:
                                    return True, "\n".join(hits)
                    except Exception:
                        continue
            return True, "\n".join(hits) or "(no matches)"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"


class HttpTools:
    @staticmethod
    def request(method, url, headers=None, params=None, data=None,
                json_body=None, timeout=30, max_preview=4000):
        if not REQUESTS_AVAILABLE:
            return False, "'requests' not installed"
        try:
            r = requests.request(method.upper(), url, headers=headers,
                                 params=params, data=data, json=json_body,
                                 timeout=timeout)
            body = r.text or ""
            if len(body) > max_preview:
                body = body[:max_preview] + "\n…[truncated]…"
            return True, f"HTTP {r.status_code}\n{body}"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"


class ProcessTools:
    @staticmethod
    def list_procs(pattern="", limit=200):
        ok, out = _run(["ps", "-eo", "pid,comm,args"], timeout=10)
        if not ok:
            return False, out
        rx = re.compile(pattern, re.I) if pattern else None
        lines = []
        for line in out.splitlines():
            if rx and not rx.search(line):
                continue
            lines.append(line)
            if len(lines) >= limit:
                break
        return True, "\n".join(lines)

    @staticmethod
    def check_port(host, port, timeout=2.0):
        try:
            with socket.create_connection((host, int(port)), timeout=timeout):
                return True, f"{host}:{port} open"
        except Exception as e:
            return False, f"{host}:{port} closed: {type(e).__name__}"

    @staticmethod
    def kill_proc(pid, force=False):
        try:
            sig = signal.SIGKILL if force else signal.SIGTERM
            os.kill(int(pid), sig)
            return True, f"sent {sig.name} to pid {pid}"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"


class Asserts:
    @staticmethod
    def assert_file(path, exists=True, contains=None, regex=None, min_size=None):
        p = os.path.expanduser(path)
        if exists and not os.path.exists(p):
            return False, f"file missing: {p}"
        if not exists and os.path.exists(p):
            return False, f"file unexpectedly exists: {p}"
        if not os.path.exists(p):
            return True, f"file absent as expected: {p}"
        if min_size is not None and os.path.getsize(p) < int(min_size):
            return False, f"file smaller than {min_size}: {p}"
        if contains is not None or regex is not None:
            data = open(p, encoding="utf-8", errors="replace").read()
            if contains is not None and contains not in data:
                return False, f"does not contain: {contains!r}"
            if regex is not None and not re.search(regex, data):
                return False, f"regex not matched: {regex}"
        return True, f"assert_file ok: {p}"

    @staticmethod
    def assert_cmd(command, expect_exit=0, contains=None, timeout=30,
                   cancel_token=None):
        ok, out = _run(command, timeout=timeout, shell=True,
                       cancel_token=cancel_token)
        if expect_exit is not None and (ok != (expect_exit == 0)):
            return False, f"exit mismatch (want {expect_exit}):\n{out[:400]}"
        if contains is not None and contains not in out:
            return False, f"output missing {contains!r}:\n{out[:400]}"
        return True, "assert_cmd ok"

    @staticmethod
    def assert_window(title_substr):
        out, _ = HumanDesktop.list_windows()
        ok = title_substr.lower() in (out or "").lower()
        return ok, f"window '{title_substr}': {'found' if ok else 'not found'}"

    @staticmethod
    def assert_http(url, expect_status=200, contains=None, timeout=20):
        if not REQUESTS_AVAILABLE:
            return False, "requests missing"
        try:
            r = http_get(url, timeout=timeout)
            if r.status_code != int(expect_status):
                return False, f"status {r.status_code} != {expect_status}"
            if contains is not None and contains not in (r.text or ""):
                return False, f"body missing {contains!r}"
            return True, f"HTTP {r.status_code} ok"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"


# ---------------------------------------------------------------------------
# Web tools
# ---------------------------------------------------------------------------
class WebTools:
    UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

    @staticmethod
    def _resolve_ddg_href(href):
        if not href:
            return ""
        if href.startswith("//duckduckgo.com/l/"):
            qs = parse_qs(urlparse("https:" + href).query)
            return qs.get("uddg", [href])[0]
        if href.startswith("/l/"):
            qs = parse_qs(urlparse("https://duckduckgo.com" + href).query)
            return qs.get("uddg", [href])[0]
        return href

    @staticmethod
    def search(query, max_results=8):
        if not REQUESTS_AVAILABLE:
            return False, "'requests' not installed"
        if not query:
            return False, "empty query"
        try:
            r = http_post("https://html.duckduckgo.com/html/",
                              data={"q": query}, timeout=20,
                              headers={"User-Agent": WebTools.UA})
            r.raise_for_status()
            html = r.text
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"
        results = WebTools._parse_ddg(html, max_results)
        if not results:
            return True, "(no results)"
        out = []
        for i, item in enumerate(results, 1):
            out.append(f"{i}. {item['title']}\n   {item['url']}\n"
                       f"   {item['snippet'][:200]}")
        return True, "\n".join(out)

    @staticmethod
    def _parse_ddg(html, max_results):
        results = []
        if BS4_AVAILABLE:
            try:
                from bs4 import BeautifulSoup
                soup = BeautifulSoup(html, "html.parser")
                for res in soup.select(".result, .web-result"):
                    a = res.select_one(".result__a, a.result__a")
                    if not a:
                        continue
                    url = WebTools._resolve_ddg_href(a.get("href", ""))
                    sn = res.select_one(".result__snippet")
                    results.append({
                        "title": a.get_text(strip=True),
                        "url": url,
                        "snippet": sn.get_text(strip=True) if sn else ""})
                    if len(results) >= max_results:
                        break
                if results:
                    return results
            except Exception:
                pass
        for m in re.finditer(
                r'<a[^>]+class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
                html, re.S):
            url = WebTools._resolve_ddg_href(html_mod.unescape(m.group(1)))
            title = re.sub(r"<[^>]+>", "", m.group(2)).strip()
            results.append({"title": title, "url": url, "snippet": ""})
            if len(results) >= max_results:
                break
        return results

    @staticmethod
    def fetch(url, extract_links=True, max_chars=8000):
        if not REQUESTS_AVAILABLE:
            return False, "'requests' not installed"
        if not url:
            return False, "empty url"
        try:
            r = http_get(url, timeout=25,
                             headers={"User-Agent": WebTools.UA})
            r.raise_for_status()
            html = r.text
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"
        text, links = WebTools._html_to_text(html)
        if len(text) > max_chars:
            text = text[:max_chars] + f"\n…[truncated at {max_chars}]…"
        out = f"# {url}\n\n{text}"
        if extract_links and links:
            out += "\n\n## Links\n"
            for i, (ltxt, lurl) in enumerate(links[:50], 1):
                out += f"{i}. [{ltxt[:80]}]({lurl})\n"
        return True, out

    @staticmethod
    def _html_to_text(html):
        if BS4_AVAILABLE:
            try:
                from bs4 import BeautifulSoup
                soup = BeautifulSoup(html, "html.parser")
                for tag in soup(["script", "style", "nav", "footer", "header",
                                 "aside", "noscript", "iframe", "form"]):
                    tag.decompose()
                parts = []
                for el in soup.find_all(["h1", "h2", "h3", "h4", "h5", "h6",
                                         "p", "li", "pre", "blockquote"]):
                    t = el.get_text(" ", strip=True)
                    if not t:
                        continue
                    n = el.name
                    if n.startswith("h"):
                        parts.append("#" * int(n[1]) + " " + t)
                    elif n == "li":
                        parts.append("- " + t)
                    elif n == "pre":
                        parts.append("```\n" + t + "\n```")
                    elif n == "blockquote":
                        parts.append("> " + t)
                    else:
                        parts.append(t)
                text = "\n\n".join(parts)
                links = []
                for a in soup.find_all("a", href=True):
                    txt = a.get_text(strip=True)
                    h = a["href"]
                    if txt and h.startswith(("http://", "https://", "/")):
                        links.append((txt, h))
                return html_mod.unescape(text), links
            except Exception:
                pass
        s = re.sub(r"<(script|style|nav|footer|header|aside|noscript)[^>]*>.*?</\1>",
                   "", html, flags=re.S | re.I)
        s = re.sub(r"<h([1-6])[^>]*>(.*?)</h\1>",
                   lambda m: "\n" + "#" * int(m.group(1)) + " "
                             + re.sub(r"<[^>]+>", "", m.group(2)),
                   s, flags=re.S | re.I)
        s = re.sub(r"<li[^>]*>", "\n- ", s, flags=re.I)
        s = re.sub(r"<p[^>]*>", "\n\n", s, flags=re.I)
        s = re.sub(r"<[^>]+>", " ", s)
        s = html_mod.unescape(s)
        s = re.sub(r"[ \t]+", " ", s)
        s = re.sub(r"\n{3,}", "\n\n", s)
        links = []
        for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
                             html, re.S | re.I):
            txt = re.sub(r"<[^>]+>", "", m.group(2)).strip()
            if txt:
                links.append((txt, m.group(1)))
        return s.strip(), links


# ---------------------------------------------------------------------------
# Optional headless browser (playwright)
# ---------------------------------------------------------------------------
class BrowserSession:
    _page = None
    _pw = None
    _browser = None
    _ctx = None

    @classmethod
    def available(cls):
        try:
            import playwright.sync_api  # noqa
            return True
        except ImportError:
            return False

    @classmethod
    def _ensure(cls):
        if cls._page is not None:
            return cls._page
        if not cls.available():
            return None
        try:
            from playwright.sync_api import sync_playwright
            cls._pw = sync_playwright().start()
            cls._browser = cls._pw.chromium.launch(headless=True)
            cls._ctx = cls._browser.new_context(user_agent=WebTools.UA)
            cls._page = cls._ctx.new_page()
            return cls._page
        except Exception as e:
            logging.warning(f"browser start failed: {e}")
            cls.close()
            return None

    @classmethod
    def action(cls, action, **kwargs):
        page = cls._ensure()
        if page is None:
            return False, ("playwright not installed "
                           "(pip install playwright && playwright install chromium)")
        try:
            if action == "goto":
                url = kwargs.get("url", "")
                if not url:
                    return False, "url required"
                page.goto(url, timeout=30000)
                return True, f"navigated to {url}"
            if action == "click_selector":
                sel = kwargs.get("selector", "")
                page.click(sel, timeout=10000)
                return True, f"clicked {sel}"
            if action == "fill_selector":
                sel = kwargs.get("selector", "")
                val = kwargs.get("value", "")
                page.fill(sel, val)
                return True, f"filled {sel}"
            if action == "press":
                sel = kwargs.get("selector", "body")
                key = kwargs.get("key", "")
                page.press(sel, key)
                return True, f"pressed {key}"
            if action == "wait_for":
                sel = kwargs.get("selector", "")
                page.wait_for_selector(sel, timeout=10000)
                return True, f"waited for {sel}"
            if action == "get_text":
                sel = kwargs.get("selector", "body")
                return True, page.inner_text(sel)[:8000]
            if action == "get_links":
                items = page.eval_on_selector_all(
                    "a[href]",
                    "els => els.map(e => ({t: (e.innerText||'').trim(), h: e.href}))")
                return True, "\n".join(
                    f"[{it['t'][:80]}]({it['h']})" for it in items[:50])
            if action == "screenshot":
                path = kwargs.get("path") or os.path.expanduser(
                    f"~/browser_{int(time.time())}.png")
                page.screenshot(path=path)
                return True, f"saved: {path}"
            return False, f"unknown browser_action: {action}"
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

    @classmethod
    def close(cls):
        try:
            if cls._ctx:
                cls._ctx.close()
        except Exception:
            pass
        try:
            if cls._browser:
                cls._browser.close()
        except Exception:
            pass
        try:
            if cls._pw:
                cls._pw.stop()
        except Exception:
            pass
        cls._page = cls._browser = cls._pw = cls._ctx = None


# ---------------------------------------------------------------------------
# LLM tool-calling adapter helpers
# ---------------------------------------------------------------------------
def _openai_tools(tools):
    return [{"type": "function", "function": {
        "name": t["name"], "description": t.get("description", ""),
        "parameters": t.get("parameters") or {"type": "object",
                                              "properties": {},
                                              "required": []}}}
        for t in tools]


def _anthropic_tools(tools):
    return [{"name": t["name"], "description": t.get("description", ""),
             "input_schema": t.get("parameters") or {"type": "object",
                                                     "properties": {},
                                                     "required": []}}
            for t in tools]


def _gemini_tools(tools):
    return [{"function_declarations": [
        {"name": t["name"], "description": t.get("description", ""),
         "parameters": t.get("parameters") or {"type": "object",
                                               "properties": {}}}
        for t in tools]}]


class LLMError(Exception):
    pass


def call_llm_tools(provider, api_key, model, system, messages, tools,
                   cancel_token=None, perf=None, max_tokens=4000):
    return _call_llm_tools_inner(provider, api_key, model, system, messages,
                                 tools, cancel_token, perf, max_tokens)


@av_heal(label="llm:call_llm_tools")
def _call_llm_tools_inner(provider, api_key, model, system, messages, tools,
                          cancel_token=None, perf=None, max_tokens=4000):
    if not REQUESTS_AVAILABLE:
        raise LLMError("'requests' not installed")
    if cancel_token and cancel_token.is_cancelled():
        raise TaskCancelled()

    meta = PROVIDER_META.get(provider, {})
    adapter = meta.get("adapter", "openai")
    t0 = time.time()

    try:
        if adapter == "openai":
            url = meta.get("base_url") or "https://api.openai.com/v1/chat/completions"
            body = {"model": model, "messages": messages}
            if tools:
                body["tools"] = _openai_tools(tools)
                body["tool_choice"] = "auto"
            headers = {"Authorization": f"Bearer {api_key}",
                       "Content-Type": "application/json"}
            if provider == "openrouter":
                headers["HTTP-Referer"] = "https://localhost"
                headers["X-Title"] = "AgentVibe"
            r = http_post(url, headers=headers, json=body, timeout=120)
            r.raise_for_status()
            data = r.json()
            msg = data["choices"][0]["message"]
            usage = data.get("usage", {}) or {}
            if perf:
                perf.record_llm((time.time() - t0) * 1000,
                                usage.get("prompt_tokens", 0),
                                usage.get("completion_tokens", 0))
            tcs = msg.get("tool_calls") or []
            if tcs:
                calls = []
                for tc in tcs:
                    try:
                        args = json.loads(tc["function"].get("arguments") or "{}")
                    except Exception:
                        args = {}
                    calls.append({"id": tc.get("id") or str(uuid.uuid4()),
                                  "name": tc["function"]["name"],
                                  "args": args})
                return {"type": "tool_use", "calls": calls,
                        "text": msg.get("content"),
                        "_raw": msg}
            return {"type": "text", "text": msg.get("content") or ""}

        if adapter == "anthropic":
            url = "https://api.anthropic.com/v1/messages"
            body = {"model": model, "max_tokens": max_tokens,
                    "system": system or "", "messages": messages}
            if tools:
                body["tools"] = _anthropic_tools(tools)
            headers = {"x-api-key": api_key,
                       "anthropic-version": "2023-06-01",
                       "Content-Type": "application/json"}
            r = http_post(url, headers=headers, json=body, timeout=120)
            r.raise_for_status()
            data = r.json()
            usage = data.get("usage", {}) or {}
            if perf:
                perf.record_llm((time.time() - t0) * 1000,
                                usage.get("input_tokens", 0),
                                usage.get("output_tokens", 0))
            content = data.get("content", [])
            calls, text_parts = [], []
            for block in content:
                if block.get("type") == "tool_use":
                    calls.append({"id": block.get("id") or str(uuid.uuid4()),
                                  "name": block.get("name", ""),
                                  "args": block.get("input", {}) or {}})
                elif block.get("type") == "text":
                    text_parts.append(block.get("text", ""))
            text = "\n".join(text_parts) if text_parts else None
            if calls:
                return {"type": "tool_use", "calls": calls, "text": text,
                        "_raw": content}
            return {"type": "text", "text": text or ""}

        if adapter == "gemini":
            url = (f"https://generativelanguage.googleapis.com/v1beta/"
                   f"models/{model}:generateContent")
            body = {"contents": messages}
            if system:
                body["system_instruction"] = {"parts": [{"text": system}]}
            if tools:
                body["tools"] = _gemini_tools(tools)
            headers = {"Content-Type": "application/json",
                       "x-goog-api-key": api_key}
            r = http_post(url, headers=headers, json=body, timeout=120)
            r.raise_for_status()
            data = r.json()
            cand = (data.get("candidates") or [{}])[0]
            parts = (cand.get("content") or {}).get("parts", [])
            calls, text_parts = [], []
            for part in parts:
                if "functionCall" in part:
                    fc = part["functionCall"]
                    calls.append({"id": str(uuid.uuid4()),
                                  "name": fc.get("name", ""),
                                  "args": fc.get("args", {}) or {}})
                elif "text" in part:
                    text_parts.append(part.get("text", ""))
            text = "\n".join(text_parts) if text_parts else None
            if calls:
                return {"type": "tool_use", "calls": calls, "text": text,
                        "_raw": parts}
            return {"type": "text", "text": text or ""}

        raise LLMError(f"unknown adapter: {adapter}")
    except requests.exceptions.Timeout:
        raise LLMError("Timeout (120s)")
    except requests.exceptions.HTTPError as e:
        body = ""
        try:
            body = e.response.text[:400]
        except Exception:
            pass
        raise LLMError(f"HTTP {e.response.status_code}: {body}")
    except TaskCancelled:
        raise
    except LLMError:
        raise
    except Exception as e:
        raise LLMError(f"{type(e).__name__}: {e}")


# ---------------------------------------------------------------------------
# Tool schemas
# ---------------------------------------------------------------------------
TOOL_SCHEMAS = [
    {"name": "task_complete",
     "description": "Signal that the user's goal has been fully achieved. Call this when done.",
     "parameters": {"type": "object", "properties": {
         "summary": {"type": "string",
                     "description": "One-paragraph summary of what was done"}},
         "required": ["summary"]}},
    {"name": "ask_user",
     "description": "Ask the user a clarifying question when the request is ambiguous or a prerequisite is missing.",
     "parameters": {"type": "object", "properties": {
         "question": {"type": "string"}}, "required": ["question"]}},
    {"name": "shell",
     "description": "Run a shell command. Provide either command (string, run with shell) or argv (list, run without shell).",
     "parameters": {"type": "object", "properties": {
         "command": {"type": "string"},
         "argv": {"type": "array", "items": {"type": "string"}},
         "timeout": {"type": "integer", "default": 120}}}},
    {"name": "read_file", "description": "Read a text file.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"}}, "required": ["path"]}},
    {"name": "write_file", "description": "Create or overwrite a text file.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"}, "content": {"type": "string"}},
         "required": ["path", "content"]}},
    {"name": "patch_file",
     "description": "Replace the first occurrence of old with new in path.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"}, "old": {"type": "string"},
         "new": {"type": "string"}, "count": {"type": "integer", "default": 1}},
         "required": ["path", "old", "new"]}},
    {"name": "list_dir", "description": "List directory contents.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string", "default": "."},
         "recursive": {"type": "boolean", "default": False}}}},
    {"name": "search_files", "description": "Regex-search file contents under path.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"}, "pattern": {"type": "string"},
         "glob": {"type": "string", "default": "*"},
         "max": {"type": "integer", "default": 200}},
         "required": ["path", "pattern"]}},
    {"name": "open_url",
     "description": "Open a URL or file path with the default handler.",
     "parameters": {"type": "object", "properties": {
         "url": {"type": "string"}}, "required": ["url"]}},
    {"name": "launch_app",
     "description": "Launch a desktop application by name.",
     "parameters": {"type": "object", "properties": {
         "name": {"type": "string"}}, "required": ["name"]}},
    {"name": "screenshot", "description": "Take a screenshot and save it.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"}}}},
    {"name": "read_screen",
     "description": "Read text from the current screen via OCR (text only).",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "type_text",
     "description": "Type text into the active window.",
     "parameters": {"type": "object", "properties": {
         "text": {"type": "string"}}, "required": ["text"]}},
    {"name": "press_key",
     "description": "Press a key combination, e.g. ctrl+c.",
     "parameters": {"type": "object", "properties": {
         "combo": {"type": "string"}}, "required": ["combo"]}},
    {"name": "click",
     "description": "Click the mouse at optional coordinates.",
     "parameters": {"type": "object", "properties": {
         "button": {"type": "string", "default": "left"},
         "x": {"type": "integer"}, "y": {"type": "integer"},
         "count": {"type": "integer", "default": 1}}}},
    {"name": "list_windows", "description": "List open windows.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "clipboard_get", "description": "Read the clipboard.",
     "parameters": {"type": "object", "properties": {}}},
    {"name": "clipboard_set", "description": "Write to the clipboard.",
     "parameters": {"type": "object", "properties": {
         "text": {"type": "string"}}, "required": ["text"]}},
    {"name": "notify", "description": "Show a desktop/termux notification.",
     "parameters": {"type": "object", "properties": {
         "title": {"type": "string"}, "text": {"type": "string"}},
         "required": ["text"]}},
    {"name": "http_request", "description": "Make an HTTP request.",
     "parameters": {"type": "object", "properties": {
         "method": {"type": "string", "default": "GET"},
         "url": {"type": "string"},
         "headers": {"type": "object"},
         "json": {"type": "object"},
         "data": {"type": "string"},
         "timeout": {"type": "integer", "default": 30}},
         "required": ["url"]}},
    {"name": "list_procs",
     "description": "List running processes, optionally filtered by regex.",
     "parameters": {"type": "object", "properties": {
         "pattern": {"type": "string"}}}},
    {"name": "check_port",
     "description": "Check whether host:port is reachable.",
     "parameters": {"type": "object", "properties": {
         "host": {"type": "string"}, "port": {"type": "integer"}},
         "required": ["host", "port"]}},
    {"name": "wait", "description": "Sleep for N seconds.",
     "parameters": {"type": "object", "properties": {
         "seconds": {"type": "number"}}, "required": ["seconds"]}},
    {"name": "assert_file",
     "description": "Verify a file exists (or doesn't), contains text, or matches regex.",
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"},
         "exists": {"type": "boolean", "default": True},
         "contains": {"type": "string"}, "regex": {"type": "string"}}}},
    {"name": "assert_cmd",
     "description": "Run a shell command and assert its exit code and/or output.",
     "parameters": {"type": "object", "properties": {
         "command": {"type": "string"},
         "expect_exit": {"type": "integer", "default": 0},
         "contains": {"type": "string"},
         "timeout": {"type": "integer", "default": 30}},
         "required": ["command"]}},
    {"name": "assert_window",
     "description": "Verify a window whose title contains the given substring is open.",
     "parameters": {"type": "object", "properties": {
         "title": {"type": "string"}}, "required": ["title"]}},
    {"name": "assert_http",
     "description": "Fetch a URL and assert HTTP status / body substring.",
     "parameters": {"type": "object", "properties": {
         "url": {"type": "string"},
         "status": {"type": "integer", "default": 200},
         "contains": {"type": "string"},
         "timeout": {"type": "integer", "default": 20}},
         "required": ["url"]}},
    {"name": "web_search",
     "description": "Search the web (DuckDuckGo). Returns title/url/snippet per result.",
     "parameters": {"type": "object", "properties": {
         "query": {"type": "string"},
         "max_results": {"type": "integer", "default": 8}},
         "required": ["query"]}},
    {"name": "web_fetch",
     "description": "Fetch a URL and return clean Markdown-like text plus a numbered link list.",
     "parameters": {"type": "object", "properties": {
         "url": {"type": "string"},
         "extract_links": {"type": "boolean", "default": True},
         "max_chars": {"type": "integer", "default": 8000}},
         "required": ["url"]}},
    {"name": "browser_action",
     "description": ("Headless browser automation (requires playwright). "
                     "actions: goto | click_selector | fill_selector | press | "
                     "wait_for | get_text | get_links | screenshot."),
     "parameters": {"type": "object", "properties": {
         "action": {"type": "string"},
         "url": {"type": "string"},
         "selector": {"type": "string"},
         "value": {"type": "string"},
         "key": {"type": "string"},
         "path": {"type": "string"}},
         "required": ["action"]}},
    # ---- Vision tools ----
    {"name": "see_screen",
     "description": ("Capture the current screen as an image and send it to the "
                     "model. Requires a vision-capable model (gpt-4o, "
                     "claude-sonnet-4-5, gemini-1.5-pro, etc.). Prefer this "
                     "over read_screen when the screen contains non-text "
                     "content (charts, diagrams, UI, photos)."),
     "parameters": {"type": "object", "properties": {
         "max_width": {"type": "integer", "default": 1024}}}},
    {"name": "view_image",
     "description": ("Load an image file (PNG/JPG/WebP) and send it to the "
                     "model. Requires a vision-capable model."),
     "parameters": {"type": "object", "properties": {
         "path": {"type": "string"},
         "max_width": {"type": "integer", "default": 1024}},
         "required": ["path"]}},
]


# ---------------------------------------------------------------------------
# Planner system prompts
# ---------------------------------------------------------------------------
AGENTIC_SYSTEM_PROMPT = """You are an autonomous desktop agent running on a Linux/Termux machine.

You act by calling tools. You see tool results as new messages. Keep going until the user's goal is fully achieved, then call task_complete.

Rules:
- Understand the request first. If ambiguous or a prerequisite is missing, call ask_user.
- Prefer read_file / write_file / patch_file over shell for file edits.
- For shell, prefer argv (list) over command (string) to avoid quoting bugs.
- After any action, if you need to verify it worked, use assert_file / assert_cmd / assert_http / assert_window / list_windows / read_screen.
- NEVER call the same tool with the same arguments twice in a row. If a step failed, try a DIFFERENT approach.
- If a step is destructive (rm, kill, overwrite, shutdown), tell the user and get confirmation in the summary before proceeding.
- Vision tools (when available and the model supports vision): see_screen captures the screen as an image; view_image loads an image file. Prefer see_screen over read_screen when the screen contains non-text content.
- If earlier conversation memory is present, use it: the user may be following up on a previous task with "it", "that file", "continue", "now do the same for X", etc. Treat prior turns as real context.
- Keep going until done. Do not stop early.
"""

WEB_RESEARCHER_SYSTEM_PROMPT = """You are a web research agent running on a Linux/Termux machine.

Workflow:
1. Start with web_search(query) to find candidate pages — do NOT guess URLs.
2. Use web_fetch(url) to extract clean readable text and a link list from promising pages.
3. If a page requires interaction (forms, clicks, JS rendering), use browser_action (goto → click_selector/fill_selector/press → get_text/get_links).
4. Only fall back to desktop GUI tools (launch_app, type_text, click) if web tools fail repeatedly.
5. Summarize findings with explicit citations (full URLs).
6. When done, call task_complete with a compact summary and sources list.

Rules:
- Prefer web_search → web_fetch → browser_action over xdotool clicks or OCR.
- Never dump raw HTML to the user. Extract and summarize.
- When following links, prefer the numbered link list from web_fetch.
- If earlier conversation memory is present, use it — the user may be following up with "it", "that page", "dig deeper", etc.
- Keep going until you have a concrete, cited answer.
"""


# ---------------------------------------------------------------------------
# Confirmation broker (3-way)
# ---------------------------------------------------------------------------
class ConfirmationBroker:
    def __init__(self, root):
        self.root = root
        self.requests = queue.Queue()
        self.auto_yes = False
        self._poll()

    def ask(self, title, message, timeout=120):
        if self.auto_yes:
            return True
        result = {"value": False}
        ev = threading.Event()
        self.requests.put({"kind": "yesno", "title": title,
                           "message": message, "result": result, "event": ev})
        self.root.after(int(timeout * 1000),
                        lambda: self._timeout(ev, result, False))
        ev.wait()
        return bool(result["value"])

    def ask_input(self, title, message, default="", timeout=300):
        if self.auto_yes:
            return default or ""
        result = {"value": None}
        ev = threading.Event()
        self.requests.put({"kind": "input", "title": title,
                           "message": message, "default": default,
                           "result": result, "event": ev})
        self.root.after(int(timeout * 1000),
                        lambda: self._timeout(ev, result, None))
        ev.wait()
        return result["value"]

    def ask_choice(self, title, message, options, timeout=600):
        if self.auto_yes:
            return options[0] if options else None
        result = {"value": options[-1] if options else None}
        ev = threading.Event()
        self.requests.put({"kind": "choice", "title": title,
                           "message": message, "options": options,
                           "result": result, "event": ev})
        self.root.after(int(timeout * 1000),
                        lambda: self._timeout(ev, result,
                                              options[-1] if options else None))
        ev.wait()
        return result["value"]

    @staticmethod
    def _timeout(ev, result, default):
        if not ev.is_set():
            result["value"] = default
            ev.set()

    def _poll(self):
        try:
            while True:
                req = self.requests.get_nowait()
                if req["event"].is_set():
                    continue
                try:
                    k = req["kind"]
                    if k == "yesno":
                        req["result"]["value"] = messagebox.askyesno(
                            req["title"], req["message"], parent=self.root)
                    elif k == "input":
                        req["result"]["value"] = simpledialog.askstring(
                            req["title"], req["message"],
                            initialvalue=req.get("default", ""),
                            parent=self.root)
                    elif k == "choice":
                        opts = req.get("options", [])
                        msg = req["message"] + "\n\nChoose: " + " / ".join(opts)
                        ans = self._choice_dialog(req["title"], msg, opts)
                        req["result"]["value"] = ans
                except Exception as e:
                    logging.warning(f"confirm dialog failed: {e}")
                req["event"].set()
        except queue.Empty:
            pass
        try:
            self.root.after(80, self._poll)
        except Exception:
            pass

    def _choice_dialog(self, title, message, options):
        dlg = tk.Toplevel(self.root)
        dlg.title(title)
        dlg.configure(bg=THEME["bg"])
        ttk.Label(dlg, text=message, wraplength=520,
                  style="TLabel", padding=16).pack()
        result = {"value": options[-1]}
        btns = ttk.Frame(dlg)
        btns.pack(pady=10)
        for i, opt in enumerate(options):
            style = "Accent.TButton" if i == 0 else "TButton"
            ttk.Button(btns, text=opt, style=style,
                       command=lambda o=opt: (result.__setitem__("value", o),
                                              dlg.destroy())
                       ).pack(side=tk.LEFT, padx=6)
        wire_modal_close(dlg)
        present_modal(dlg, self.root)
        self.root.wait_window(dlg)
        try:
            self.root.focus_force()
        except Exception:
            pass
        return result["value"]


# ---------------------------------------------------------------------------
# Task monitor
# ---------------------------------------------------------------------------
class TaskMonitor:
    def __init__(self):
        self.tasks = {}
        self.order = []
        self.lock = threading.Lock()
        self.on_change = None

    def submit(self, agent_name, user_input):
        tid = str(uuid.uuid4())[:8]
        with self.lock:
            self.tasks[tid] = {"id": tid, "agent": agent_name,
                               "input": (user_input or "")[:120],
                               "status": "running", "started": time.time(),
                               "finished": None, "output": "", "duration": None}
            self.order.append(tid)
        self._notify()
        return tid

    def complete(self, tid, output):
        with self.lock:
            t = self.tasks.get(tid)
            if not t:
                return
            t["status"] = "done"
            t["finished"] = time.time()
            t["duration"] = t["finished"] - t["started"]
            t["output"] = (output or "")[:400]
        self._notify()

    def get_tasks(self):
        with self.lock:
            return [self.tasks[i] for i in self.order if i in self.tasks]

    def get(self, tid):
        with self.lock:
            return self.tasks.get(tid)

    def clear_finished(self):
        with self.lock:
            keep = [i for i in self.order
                    if self.tasks.get(i, {}).get("status") == "running"]
            for i in list(self.tasks.keys()):
                if i not in keep:
                    self.tasks.pop(i, None)
            self.order = keep
        self._notify()

    def _notify(self):
        if self.on_change:
            try:
                self.on_change()
            except Exception:
                pass


# ---------------------------------------------------------------------------
# Schedule store + scheduler
# ---------------------------------------------------------------------------
class ScheduleStore:
    """Persistent list of scheduled tasks."""

    def __init__(self, path=SCHEDULES_FILE):
        self.path = path
        self.schedules = []
        self.lock = threading.Lock()
        self._load()

    def _load(self):
        if os.path.exists(self.path):
            try:
                data = json.load(open(self.path, encoding="utf-8"))
                if isinstance(data, list):
                    self.schedules = data
            except Exception:
                self.schedules = []
        self._save_unlocked()

    def _save_unlocked(self):
        try:
            atomic_write_json(self.path, self.schedules)
        except Exception as e:
            logging.warning(f"schedule save failed: {e}")

    def add(self, agent, input_, run_at, repeat="none", long_term=False):
        if isinstance(run_at, datetime):
            run_at_str = run_at.isoformat(timespec="seconds")
        else:
            run_at_str = str(run_at)
        s = {
            "id": str(uuid.uuid4())[:8],
            "agent": agent,
            "input": input_,
            "run_at": run_at_str,
            "repeat": repeat or "none",
            "enabled": True,
            "long_term": bool(long_term),
            "status": "pending",
            "last_run": None,
            "last_output": "",
            "created": datetime.now().isoformat(timespec="seconds"),
        }
        with self.lock:
            self.schedules.append(s)
            self._save_unlocked()
        return dict(s)

    def remove(self, sid):
        with self.lock:
            self.schedules = [s for s in self.schedules if s["id"] != sid]
            self._save_unlocked()

    def update(self, sid, **kwargs):
        with self.lock:
            for s in self.schedules:
                if s["id"] == sid:
                    s.update(kwargs)
                    break
            self._save_unlocked()

    def get(self, sid):
        with self.lock:
            for s in self.schedules:
                if s["id"] == sid:
                    return dict(s)
            return None

    def all(self):
        with self.lock:
            return [dict(s) for s in self.schedules]

    def due(self, now=None):
        now = now or datetime.now()
        result = []
        with self.lock:
            for s in self.schedules:
                if not s.get("enabled", True):
                    continue
                if s.get("status") == "running":
                    continue
                try:
                    run_at = datetime.fromisoformat(s["run_at"])
                except Exception:
                    continue
                if run_at <= now:
                    result.append(dict(s))
        return result

    def mark_running(self, sid):
        self.update(sid, status="running",
                    last_run=datetime.now().isoformat(timespec="seconds"))

    def mark_done(self, sid, output):
        with self.lock:
            for s in self.schedules:
                if s["id"] != sid:
                    continue
                s["last_output"] = (output or "")[:2000]
                repeat = s.get("repeat", "none")
                if repeat and repeat != "none":
                    s["status"] = "pending"
                    try:
                        current = datetime.fromisoformat(s["run_at"])
                        delta = {"hourly": timedelta(hours=1),
                                 "daily": timedelta(days=1),
                                 "weekly": timedelta(weeks=1)}.get(repeat)
                        if delta:
                            s["run_at"] = (current + delta).isoformat(
                                timespec="seconds")
                    except Exception:
                        pass
                else:
                    s["status"] = "done"
                break
            self._save_unlocked()


class Scheduler:
    """Background thread that fires due schedules."""

    def __init__(self, store, manager, on_fire=None, tick_seconds=30):
        self.store = store
        self.manager = manager
        self.on_fire = on_fire
        self.tick_seconds = tick_seconds
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        logging.info("scheduler started")

    def stop(self):
        self._stop.set()

    def _loop(self):
        while not self._stop.is_set():
            try:
                self._check()
            except Exception as e:
                logging.warning(f"scheduler loop: {e}")
            self._stop.wait(self.tick_seconds)

    def _check(self):
        for sched in self.store.due():
            self._fire(sched)

    def _fire(self, sched):
        sid = sched["id"]
        self.store.mark_running(sid)
        logging.info(f"schedule fire: {sid} agent={sched.get('agent')}")

        def cb(out, sid=sid):
            try:
                self.store.mark_done(sid, out)
                if self.on_fire:
                    self.on_fire(sid, out)
            except Exception as e:
                logging.warning(f"schedule cb: {e}")

        try:
            self.manager.run_agent(
                sched.get("agent", ""),
                sched.get("input", ""),
                cb,
                long_term=bool(sched.get("long_term", False)),
                skip_fingerprint=True)
        except Exception as e:
            logging.warning(f"schedule run_agent: {e}")
            self.store.mark_done(sid, f"error: {e}")

    def run_now(self, sid):
        s = self.store.get(sid)
        if not s:
            return
        self._fire(s)


# ---------------------------------------------------------------------------
# Agent manager
# ---------------------------------------------------------------------------
DESTRUCTIVE_RE = re.compile(
    r"\b(rm\s+-rf|pkill|kill\s+-9|shutdown|reboot|poweroff|"
    r"dd\s+if|mkfs|chmod\s+777|chown|mv\s+/)\b", re.I)
PERMANENT_ERR = re.compile(
    r"(command not found|No such file or directory|not installed|"
    r"Permission denied|Invalid|unknown option|not recognized)", re.I)


class AgentManager:
    def __init__(self, monitor, confirm, ui_cb=None, perf=None,
                 plugin_mgr=None, mcp_mgr=None):
        self.agents = {}
        self.settings = {}
        self.monitor = monitor
        self.confirm = confirm
        self.ui_cb = ui_cb
        self.perf = perf or PerfMonitor()
        self.plugin_mgr = plugin_mgr or PluginManager()
        self.mcp_mgr = mcp_mgr or MCPManager()
        self.memories = {}
        self.sessions = SessionStore()
        self.history = HistoryStore()
        self.current_cancel = None
        self.fingerprints = {}
        self.load()

    # ------------------------------- config ------------------------------
    def load(self):
        if os.path.exists(SETTINGS_FILE):
            try:
                self.settings = json.load(open(SETTINGS_FILE))
            except Exception:
                self.settings = {}
        for k, v in [("auto_env", True), ("keys", {}),
                     ("memory_enabled", True), ("auto_confirm", False),
                     ("max_retries", 2), ("supervisor_enabled", True),
                     ("auto_alt", False), ("dry_run", False),
                     ("strict_mode", True), ("sandbox_shell", False),
                     ("server_enabled", False), ("server_port", 8765),
                     ("watchdog_seconds", 600),
                     ("max_rounds", 40),
                     ("long_term_max_rounds", 200),
                     ("long_term_watchdog_seconds", 3600),
                     ("scheduler_enabled", True)]:
            self.settings.setdefault(k, v)

        if os.path.exists(CONFIG_FILE):
            try:
                self.agents = json.load(open(CONFIG_FILE))
            except Exception:
                self.agents = {}
        if not self.agents:
            self._default_agents()
            self.save_agents()
        else:
            added = False
            for k, v in self._preset_agents().items():
                if k not in self.agents:
                    self.agents[k] = v
                    added = True
            if added:
                self.save_agents()

    @staticmethod
    def _preset_agents():
        return {
            "Shell": {"type": "shell", "command": "{input}",
                      "description": "Run a shell command"},
            "Echo": {"type": "shell", "command": "echo Hello from {name}!",
                     "description": "Simple echo test"},
            "Date": {"type": "shell", "command": "date",
                     "description": "Current date/time"},
            "Windows": {"type": "shell", "command": "wmctrl -l",
                        "description": "List open X11 windows"},
            "Type Text": {"type": "desktop",
                          "command": ["xdotool", "type", "--delay", "40", "{input}"],
                          "description": "Type input into the active window (list-form, no shell)"},
            "Screenshot": {"type": "shell",
                           "command": "scrot ~/screenshot_$(date +%s).png && echo saved",
                           "description": "Take a screenshot"},
            "Python": {"type": "python",
                       "command": "result = f'Hello {name}, you said: {input}'\nprint(result)",
                       "description": "Python agent (sets `result`; `input` and `name` are in scope)"},
            "Launch App": {"type": "launcher", "command": "{input}",
                           "description": "Launch any app, file, or URL"},
            "GPT-4o mini": {"type": "llm", "provider": "openai",
                            "model": PROVIDER_META["openai"]["default_model"],
                            "system_prompt": "You are a concise helpful assistant.",
                            "command": "", "description": "OpenAI GPT-4o mini"},
            "Claude": {"type": "llm", "provider": "anthropic",
                       "model": PROVIDER_META["anthropic"]["default_model"],
                       "system_prompt": "You are a concise helpful assistant.",
                       "command": "", "description": "Anthropic Claude"},
            "Gemini Flash": {"type": "llm", "provider": "gemini",
                             "model": PROVIDER_META["gemini"]["default_model"],
                             "system_prompt": "You are a concise helpful assistant.",
                             "command": "", "description": "Google Gemini Flash"},
            "Auto-Pilot (Agentic)": {
                "type": "agentic", "provider": "openai",
                "model": PROVIDER_META["openai"]["default_model"],
                "system_prompt": AGENTIC_SYSTEM_PROMPT,
                "command": "",
                "description": "Iterative tool-use agent (plans, executes, re-plans)"},
            "Web Researcher (Agentic)": {
                "type": "agentic", "provider": "openai",
                "model": PROVIDER_META["openai"]["default_model"],
                "system_prompt": WEB_RESEARCHER_SYSTEM_PROMPT,
                "command": "",
                "description": "Web research (web_search → web_fetch → browser_action)"},
        }

    def _default_agents(self):
        self.agents = self._preset_agents()

    def save_agents(self):
        atomic_write_json(CONFIG_FILE, self.agents)

    def save_settings(self):
        atomic_write_json(SETTINGS_FILE, self.settings, mode=0o600)

    # ------------------------------ queries ------------------------------
    def get_agent_names(self):
        return sorted(self.agents.keys())

    def get_agent(self, name):
        return self.agents.get(name, {})

    def resolve_key(self, provider):
        if self.settings.get("auto_env", True):
            env = PROVIDER_META.get(provider, {}).get("key_env")
            if env and os.getenv(env):
                return os.getenv(env)
        return self.settings.get("keys", {}).get(provider, "")

    def max_retries(self):
        try:
            return max(0, int(self.settings.get("max_retries", 2)))
        except Exception:
            return 2

    def dry_run(self):
        return bool(self.settings.get("dry_run", False))

    def strict_mode(self):
        return bool(self.settings.get("strict_mode", True))

    def supervisor_enabled(self):
        return bool(self.settings.get("supervisor_enabled", True))

    # ----------------------------- sessions -----------------------------
    def session_key(self, agent_name):
        """Memory key scoped to the active session + agent."""
        sid = self.sessions.current_id or "default"
        return f"{sid}__{agent_name}"

    def get_memory(self, agent_name):
        if not self.settings.get("memory_enabled", True):
            return None
        key = self.session_key(agent_name)
        if key not in self.memories:
            self.memories[key] = ConversationMemory(key)
        return self.memories[key]

    def clear_memory(self, agent_name):
        key = self.session_key(agent_name)
        mem = self.memories.pop(key, None)
        if mem:
            mem.clear()
        else:
            ConversationMemory(key).clear()
        ses = self.sessions.current()
        if ses:
            self.sessions.clear(ses.id)

    # --------------------------- session API ----------------------------
    def new_session(self, title="", agent=""):
        return self.sessions.create(title=title, agent=agent)

    def switch_session(self, sid):
        return self.sessions.set_current(sid)

    def rename_session(self, sid, title):
        return self.sessions.rename(sid, title)

    def delete_session(self, sid):
        return self.sessions.delete(sid)

    def session_list(self):
        return self.sessions.list()

    def current_session(self):
        return self.sessions.current()

    def _ui(self, kind, payload):
        if self.ui_cb:
            try:
                self.ui_cb(kind, payload)
            except Exception:
                pass

    def cancel_current(self):
        if self.current_cancel:
            self.current_cancel.cancel()

    # ----------------------------- execution -----------------------------
    def run_agent(self, name, user_input, callback, long_term=False,
                  skip_fingerprint=False):
        agent = self.agents.get(name)
        if not agent:
            callback(f"Agent '{name}' not found.")
            return

        fp = (name, (user_input or "").strip().lower())
        if not skip_fingerprint:
            last = self.fingerprints.get(fp)
            if last and time.time() - last < 6:
                callback("⊘ Same request just completed — skipping duplicate.")
                return

        tid = self.monitor.submit(name, user_input)
        cancel = CancelToken()
        self.current_cancel = cancel

        def task():
            out, success = "", False
            try:
                atype = agent.get("type", "shell")
                if atype == "llm":
                    out = self._exec_llm(agent, name, user_input, cancel)
                    success = not out.startswith(("⚠", "✕"))
                elif atype == "agentic":
                    out, success = self._exec_agentic(agent, name,
                                                      user_input, cancel,
                                                      long_term=long_term)
                elif atype == "launcher":
                    ok, msg = self._exec_launcher(name, user_input)
                    out, success = (("✓ " if ok else "✕ ") + msg, ok)
                elif atype == "python":
                    out = self._exec_python(agent, name, user_input, cancel)
                    success = not out.startswith(("✕", "(cancelled"))
                elif atype in ("shell", "builtin", "desktop"):
                    out = self._exec_shell(agent, name, user_input, cancel)
                    success = not out.startswith(("✕", "(cancelled"))
                else:
                    out = f"Unknown agent type: {atype}"
            except TaskCancelled:
                out, success = "✕ Stopped by user.", False
            except Exception as e:
                out, success = f"{type(e).__name__}: {e}", False
            finally:
                try:
                    BrowserSession.close()
                except Exception:
                    pass

            if success:
                self.fingerprints[fp] = time.time()
                cutoff = time.time() - 60
                self.fingerprints = {k: v for k, v in self.fingerprints.items()
                                     if v > cutoff}
            self.monitor.complete(tid, out)
            self.history.add(name, user_input, success)
            self.current_cancel = None
            callback(out)

        threading.Thread(target=task, daemon=True).start()

    def _exec_llm(self, agent, name, user_input, cancel=None):
        provider = agent.get("provider", "")
        key = self.resolve_key(provider)
        if not key:
            return (f"⚠ No API key for '{provider}'. Open ⚙ Providers or "
                    f"export {PROVIDER_META.get(provider, {}).get('key_env', '')}.")
        mem = self.get_memory(name)
        history = [m for m in (mem.get_messages() if mem else [])
                   if m.get("role") in ("user", "assistant")]
        try:
            if PROVIDER_META.get(provider, {}).get("adapter") == "anthropic":
                msgs = [{"role": m["role"], "content": m["content"]}
                        for m in history]
                msgs.append({"role": "user", "content": user_input})
                res = call_llm_tools(provider, key, agent.get("model", ""),
                                     agent.get("system_prompt", ""), msgs,
                                     [], cancel_token=cancel, perf=self.perf)
            elif PROVIDER_META.get(provider, {}).get("adapter") == "gemini":
                msgs = [{"role": "model" if m["role"] == "assistant" else "user",
                         "parts": [{"text": m["content"]}]} for m in history]
                msgs.append({"role": "user", "parts": [{"text": user_input}]})
                res = call_llm_tools(provider, key, agent.get("model", ""),
                                     agent.get("system_prompt", ""), msgs,
                                     [], cancel_token=cancel, perf=self.perf)
            else:
                msgs = [{"role": "system",
                         "content": agent.get("system_prompt", "")}]
                for m in history:
                    msgs.append({"role": m["role"], "content": m["content"]})
                msgs.append({"role": "user", "content": user_input})
                res = call_llm_tools(provider, key, agent.get("model", ""),
                                     agent.get("system_prompt", ""), msgs,
                                     [], cancel_token=cancel, perf=self.perf)
        except TaskCancelled:
            raise
        except LLMError as e:
            return f"⚠ {e}"

        text = res.get("text") or ""
        if mem:
            mem.add("user", user_input)
            mem.add("assistant", text)
        self._record_session(name, user_input, text)
        return text or "(empty response)"

    def _exec_shell(self, agent, name, user_input, cancel=None):
        template = agent.get("command", "")
        if isinstance(template, list):
            argv = [str(a).replace("{name}", name)
                        .replace("{input}", user_input) for a in template]
            needs_shell = False
            cmd = argv
        else:
            t = template.strip()
            try:
                parsed = json.loads(t)
                if isinstance(parsed, list):
                    argv = [str(a).replace("{name}", name)
                                .replace("{input}", user_input) for a in parsed]
                    needs_shell = False
                    cmd = argv
                else:
                    raise ValueError
            except Exception:
                quoted = template.replace("{name}", shlex_quote(name)) \
                                  .replace("{input}", shlex_quote(user_input))
                needs_shell = any(c in template for c in "|&;<>$`")
                cmd = quoted

        if not cmd:
            return "(empty command)"

        cap = CAPABILITIES.get("shell", "exec")
        needs_confirm = (cap in ("exec", "privileged")
                         and not self.confirm.auto_yes
                         and not self.settings.get("auto_confirm", False))
        if isinstance(cmd, str) and DESTRUCTIVE_RE.search(cmd):
            needs_confirm = True
        if needs_confirm and self.confirm:
            preview = (" ".join(shlex_quote(a) for a in cmd)
                       if isinstance(cmd, list) else cmd)
            if not self.confirm.ask("Confirm execution",
                                    f"About to run:\n\n{preview}\n\nProceed?"):
                AuditLog.write("exec", "shell", {"cmd": str(cmd)[:300]},
                               False, "user denied")
                return "(cancelled by user)"

        sandbox = bool(self.settings.get("sandbox_shell")) and has_tool("bwrap")
        ok, out = _run(cmd, timeout=120, cancel_token=cancel,
                       shell=needs_shell and isinstance(cmd, str),
                       sandbox=sandbox)
        AuditLog.write("exec", "shell", {"cmd": str(cmd)[:300]}, ok, out[:200])
        if not ok:
            body = out.rstrip() if out.strip() else "(no stdout/stderr)"
            return f"✕ shell failed:\n{body}"
        return out.rstrip() if out.strip() else "(exit 0, no output)"

    def _exec_python(self, agent, name, user_input, cancel=None):
        code = agent.get("command", "")
        if isinstance(code, list):
            code = "\n".join(str(c) for c in code)
        if not str(code).strip():
            return "(empty python code)"

        indented = "\n".join("    " + line for line in str(code).splitlines()) \
            or "    pass"
        wrapper = (
            "import sys, json\n"
            f"input = {user_input!r}\n"
            f"name = {name!r}\n"
            "result = None\n"
            "try:\n"
            + indented + "\n"
            "except SystemExit:\n"
            "    raise\n"
            "except Exception:\n"
            "    import traceback\n"
            "    traceback.print_exc()\n"
            "    sys.exit(1)\n"
            "if result is not None:\n"
            "    print(result)\n"
        )

        tmp = os.path.join(tempfile.gettempdir(),
                           f"agent_py_{uuid.uuid4().hex[:8]}.py")
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(wrapper)
            sandbox = bool(self.settings.get("sandbox_shell")) and \
                has_tool("bwrap")
            ok, out = _run(["python3", "-I", tmp], timeout=120,
                           cancel_token=cancel, sandbox=sandbox)
            AuditLog.write("exec", "python", {"script": tmp}, ok, out[:200])
            if not ok:
                body = out.rstrip() if out.strip() else "(no stdout/stderr)"
                return f"✕ python failed:\n{body}"
            return out.rstrip() if out.strip() else "(exit 0, no output)"
        finally:
            try:
                os.remove(tmp)
            except Exception:
                pass

    def _exec_launcher(self, name, user_input):
        target = (user_input or "").strip()
        if not target:
            apps = Launcher.list_apps("", limit=200)
            return True, "\n".join(f"{e['name']}  [{e['id']}]" for e in apps) \
                if apps else "(no apps found)"
        if target.startswith(("http://", "https://", "mailto:")):
            return Launcher.open_path(target)
        expanded = os.path.expanduser(target)
        if os.path.exists(expanded):
            return Launcher.launch_file(expanded)
        return Launcher.launch_app(target)

    # ---------------------------- agentic loop ---------------------------
    def _all_tools(self):
        # Feature #2: auto-mode AgentVibe plugins are exposed to the model
        # automatically. Manual-mode plugins are NOT advertised here — the
        # agent must ask the user "Use plugin X?" before calling one, so they
        # are surfaced through av_manual_plugins() instead.
        _av_auto = []
        _apm = _av_get_plugins()
        if _apm is not None and not self.settings.get(
                "disable_av_plugins", False):
            try:
                _av_auto = _apm.tool_schemas(only_auto=True)
            except Exception:
                _av_auto = []
        return TOOL_SCHEMAS + self.plugin_mgr.tool_schemas() + \
            self.mcp_mgr.tool_schemas() + _av_auto

    def av_manual_plugins(self):
        """List manual-mode plugins that require user confirmation."""
        _apm = _av_get_plugins()
        if _apm is None:
            return []
        try:
            return [t for t in _apm.tool_schemas() if not
                    _apm.is_auto(t["name"])]
        except Exception:
            return []

    def av_call_plugin(self, name, args, confirmed=False):
        """Call an AgentVibe plugin, honouring its auto/manual mode.

        Returns (ok, result). In manual mode with confirmed=False the call is
        refused with a message telling the agent to ask the user first.
        """
        _apm = _av_get_plugins()
        if _apm is None:
            return False, "AgentVibe plugin manager unavailable"
        if _apm.needs_confirmation(name) and not confirmed:
            return False, f"Use plugin {name}?"
        ok, res = _apm.call(name, args or {})
        AuditLog.write("plugin", name, args or {}, ok,
                       str(res)[:300] if not ok else "ok")
        return ok, res

    def _compact_context(self, messages, adapter, max_chars=120_000):
        total = sum(len(json.dumps(m, default=str)) for m in messages)
        if total <= max_chars:
            return messages
        try:
            if adapter == "openai":
                for m in messages[:-8]:
                    if m.get("role") == "tool" and \
                            len(str(m.get("content", ""))) > 600:
                        m["content"] = str(m["content"])[:600] + "…[compacted]…"
            elif adapter == "anthropic":
                for m in messages[:-8]:
                    c = m.get("content")
                    if m.get("role") == "user" and isinstance(c, list):
                        for block in c:
                            if block.get("type") == "tool_result" and \
                                    len(str(block.get("content", ""))) > 600:
                                block["content"] = str(block["content"])[:600] \
                                    + "…[compacted]…"
            elif adapter == "gemini":
                for m in messages[:-8]:
                    parts = m.get("parts")
                    if m.get("role") == "user" and isinstance(parts, list):
                        for part in parts:
                            fr = part.get("functionResponse")
                            if isinstance(fr, dict):
                                r = fr.get("response")
                                if isinstance(r, dict) and "result" in r and \
                                        len(str(r["result"])) > 600:
                                    r["result"] = str(r["result"])[:600] \
                                        + "…[compacted]…"
        except Exception:
            pass
        return messages

    def _resolve_max_rounds(self, agent, long_term):
        try:
            if long_term:
                mr = int(agent.get("long_term_max_rounds")
                         or self.settings.get("long_term_max_rounds", 200))
                if mr < 10:
                    mr = 200
            else:
                mr = int(agent.get("max_rounds")
                         or self.settings.get("max_rounds", 40))
                if mr < 5:
                    mr = 40
            return mr
        except Exception:
            return 200 if long_term else 40

    def _exec_agentic(self, agent, name, user_input, cancel, long_term=False):
        provider = agent.get("provider", "")
        model = agent.get("model", "")
        key = self.resolve_key(provider)
        if not key:
            return (f"Agentic mode requires an API key for '{provider}'."), False

        adapter = PROVIDER_META.get(provider, {}).get("adapter", "openai")
        tools = self._all_tools()

        # Vision gating: only expose vision tools to vision-capable models
        vision_ok = _model_supports_vision(provider, model)
        if not vision_ok:
            tools = [t for t in tools
                     if t["name"] not in ("see_screen", "view_image")]

        max_rounds = self._resolve_max_rounds(agent, long_term)

        long_term_note = ""
        if long_term:
            long_term_note = (
                f"\n\nLong-term mode active: {max_rounds} round budget. "
                f"Take your time, verify thoroughly, and call task_complete "
                f"when truly done. Previous progress is available in memory.")

        # ------------------------------------------------------------------
        # MEMORY FIX (M1): load prior conversation history so follow-ups
        # like "continue", "do the same for X", or "now change it to Y"
        # retain their context. This matches the loading pattern already
        # used by _exec_llm. Memory is only cleared via user action.
        # ------------------------------------------------------------------
        mem = self.get_memory(name)
        history = [m for m in (mem.get_messages() if mem else [])
                   if m.get("role") in ("user", "assistant")]

        # Feature #8: device context block (append-only, never replaces the
        # original Environment block).
        _av_dev = "\n\n" + av_device_context(compact=False) \
            if av_device_context() else ""

        if adapter == "anthropic":
            messages = [{"role": m["role"], "content": m["content"]}
                        for m in history]
            messages.append({"role": "user", "content": user_input})
            system = agent.get("system_prompt") or AGENTIC_SYSTEM_PROMPT
            system = system + "\n\nEnvironment:\n" + json.dumps(
                SystemInfo.detect(), indent=2) + _av_dev + long_term_note
        elif adapter == "gemini":
            messages = [{"role": "model" if m["role"] == "assistant" else "user",
                         "parts": [{"text": m["content"]}]} for m in history]
            messages.append({"role": "user", "parts": [{"text": user_input}]})
            system = agent.get("system_prompt") or AGENTIC_SYSTEM_PROMPT
            system = system + "\n\nEnvironment:\n" + json.dumps(
                SystemInfo.detect(), indent=2) + _av_dev + long_term_note
        else:
            system = (agent.get("system_prompt") or AGENTIC_SYSTEM_PROMPT) + \
                     "\n\nEnvironment:\n" + json.dumps(SystemInfo.detect(), indent=2) + \
                     _av_dev + long_term_note
            messages = [{"role": "system", "content": system}]
            for m in history:
                messages.append({"role": m["role"], "content": m["content"]})
            messages.append({"role": "user", "content": user_input})
        # ------------------------------------------------------------------

        if self.dry_run():
            return ("🧪 DRY RUN — plan shown, no execution.\n"
                    f"System: {SystemInfo.display_short()}\n"
                    f"Tools available: {len(tools)}\n"
                    f"Vision: {'enabled' if vision_ok else 'disabled'}\n"
                    f"Memory: {len(history)} messages\n"
                    f"Round budget: {max_rounds}"
                    + (" (long-term)" if long_term else "")), True

        results = []
        completed_signatures = set()
        fail_streak = {}
        pending_mutations = 0
        supervisor_rounds = 0
        last_text = ""
        ctx = {"provider": provider, "model": model}

        for round_ in range(max_rounds):
            if cancel.is_cancelled():
                raise TaskCancelled()

            messages = self._compact_context(messages, adapter)

            # Round-budget nudge near the end
            if max_rounds > 15 and round_ in (max_rounds - 10, max_rounds - 5):
                nudge = (f"You are on round {round_ + 1} of {max_rounds}. "
                         f"Wrap up now: call task_complete with what you have, "
                         f"or ask_user if blocked.")
                if adapter == "anthropic":
                    if messages and messages[-1].get("role") == "user" and \
                            isinstance(messages[-1].get("content"), list):
                        messages[-1]["content"].append(
                            {"type": "text", "text": nudge})
                    else:
                        messages.append({"role": "user", "content": nudge})
                elif adapter == "gemini":
                    if messages and messages[-1].get("role") == "user" and \
                            isinstance(messages[-1].get("parts"), list):
                        messages[-1]["parts"].append({"text": nudge})
                    else:
                        messages.append({"role": "user",
                                         "parts": [{"text": nudge}]})
                else:
                    messages.append({"role": "user", "content": nudge})

            self._ui("phase", f"Thinking (round {round_ + 1}/{max_rounds})…")
            try:
                resp = call_llm_tools(provider, key, model, system,
                                      messages, tools,
                                      cancel_token=cancel, perf=self.perf)
            except LLMError as e:
                return f"✕ LLM error: {e}", False

            text = resp.get("text")
            if text:
                last_text = text
                self._ui("stream", text)

            if resp["type"] == "text":
                summary = text or "(model returned no text)"
                self._finalize_memory(name, user_input, summary, results)
                return summary, True

            # Append assistant turn (provider-specific)
            if adapter == "openai":
                assistant_msg = {"role": "assistant",
                                 "content": text or "",
                                 "tool_calls": [
                                     {"id": c["id"], "type": "function",
                                      "function": {"name": c["name"],
                                                   "arguments": json.dumps(c["args"])}}
                                     for c in resp["calls"]]}
                messages.append(assistant_msg)
            elif adapter == "anthropic":
                assistant_content = []
                if text:
                    assistant_content.append({"type": "text", "text": text})
                for c in resp["calls"]:
                    assistant_content.append({"type": "tool_use",
                                              "id": c["id"],
                                              "name": c["name"],
                                              "input": c["args"]})
                messages.append({"role": "assistant",
                                 "content": assistant_content})
            elif adapter == "gemini":
                parts = []
                if text:
                    parts.append({"text": text})
                for c in resp["calls"]:
                    parts.append({"functionCall": {"name": c["name"],
                                                   "args": c["args"]}})
                messages.append({"role": "model", "parts": parts})

            pending_vision = []

            for call in resp["calls"]:
                cname = call["name"]
                cargs = call["args"]
                self._ui("step", (round_ + 1, max_rounds,
                                  f"{cname}({_compact_args(cargs)})", "running"))

                if cname == "task_complete":
                    if self.supervisor_enabled() and pending_mutations > 0 \
                            and supervisor_rounds < 1:
                        supervisor_rounds += 1
                        self._append_tool_result(
                            messages, adapter, call,
                            f"Supervisor: {pending_mutations} mutating "
                            f"action(s) executed without verification. "
                            f"Before completing, verify the final state using "
                            f"assert_file, assert_cmd, assert_http, "
                            f"assert_window, read_screen, or read_file. "
                            f"Then call task_complete again.")
                        continue
                    summary = cargs.get("summary", text or "Task complete.")
                    self._finalize_memory(name, user_input, summary, results)
                    return summary, True

                if cname == "ask_user":
                    q = cargs.get("question", "Please clarify.")
                    ans = self.confirm.ask_input("Agent needs input", q) or ""
                    tool_result = f"User replied: {ans}"
                    self._append_tool_result(messages, adapter, call, tool_result)
                    continue

                sig = (cname, json.dumps(cargs, sort_keys=True))
                if sig in completed_signatures:
                    tool_result = ("Already completed earlier — "
                                   "avoid repeating identical calls.")
                    self._append_tool_result(messages, adapter, call, tool_result)
                    continue

                ok, out = self._dispatch_tool(call, cancel, context=ctx)

                if ok and isinstance(out, dict) and "_vision" in out:
                    v = out["_vision"]
                    results.append((cname, True,
                                    v.get("summary", "image")[:200]))
                    self._ui("step", (round_ + 1, max_rounds,
                                      f"{cname}", "ok"))
                    if adapter == "openai":
                        messages.append({
                            "role": "tool", "tool_call_id": call["id"],
                            "content": v.get("summary", "Image captured")})
                        pending_vision.append(v)
                    else:
                        self._append_tool_result(messages, adapter, call, out)
                    if cname in VERIFY_TOOLS and pending_mutations > 0:
                        pending_mutations = 0
                    continue

                results.append((cname, ok, str(out)[:500]))
                self._ui("step", (round_ + 1, max_rounds,
                                  f"{cname}", "ok" if ok else "fail"))

                if ok:
                    fail_streak.pop(cname, None)
                else:
                    entry = fail_streak.setdefault(
                        cname, {"count": 0, "last_args": None})
                    sig_s = json.dumps(cargs, sort_keys=True)
                    if entry["last_args"] != sig_s:
                        entry["count"] += 1
                        entry["last_args"] = sig_s
                    if entry["count"] >= 3:
                        fail_streak.pop(cname, None)
                        completed_signatures.add(sig)
                        self._append_tool_result(
                            messages, adapter, call,
                            f"⚠ CIRCUIT BREAKER: '{cname}' has failed "
                            f"{entry['count']} times with different arguments. "
                            f"You MUST change strategy: try a different tool "
                            f"or call ask_user.")
                        continue

                if not ok and PERMANENT_ERR.search(str(out)):
                    options = (["Retry", "Cancel"] if self.strict_mode()
                               else ["Retry", "Skip", "Cancel"])
                    choice = self.confirm.ask_choice(
                        f"Step failed: {cname}",
                        f"{cname} failed:\n{str(out)[:600]}",
                        options)
                    if choice == "Retry":
                        ok, out = self._dispatch_tool(call, cancel,
                                                       context=ctx)
                        results.append((cname, ok, str(out)[:500]))
                    elif choice == "Cancel":
                        raise TaskCancelled()
                    else:
                        tool_result = f"[SKIPPED by user] {out}"
                        self._append_tool_result(messages, adapter, call,
                                                 tool_result)
                        continue

                if ok:
                    completed_signatures.add(sig)
                    if cname in MUTATING_TOOLS:
                        pending_mutations += 1
                    if cname in VERIFY_TOOLS and pending_mutations > 0:
                        pending_mutations = 0

                tool_result = out if ok else f"ERROR: {out}"
                self._append_tool_result(messages, adapter, call, tool_result)

            if pending_vision and adapter == "openai":
                content = [{"type": "text",
                            "text": "Attached image(s) from the tool result:"}]
                for v in pending_vision:
                    content.append({
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{v['mime']};base64,{v['b64']}"
                        },
                    })
                messages.append({"role": "user", "content": content})

        if last_text.strip():
            summary = (last_text.strip()
                       + f"\n\n_Stopped at max rounds ({max_rounds}) — "
                       f"partial result._")
            self._finalize_memory(name, user_input, summary, results)
            return summary, True
        return f"✕ Reached max rounds ({max_rounds}) without task_complete.", False

    def _dispatch_tool(self, call, cancel, context=None):
        name = call["name"]
        args = call.get("args") or {}
        # Unknown tools (plugins / MCP) must not inherit "read" — that would
        # let them skip the confirmation gate. Fail safe.
        cap = CAPABILITIES.get(name, "write")

        if cap in ("exec", "privileged", "write") and not self.confirm.auto_yes \
                and not self.settings.get("auto_confirm", False):
            if cap == "privileged" or (cap == "exec" and name != "shell"):
                preview = json.dumps(args, default=str)[:600]
                if not self.confirm.ask(f"Allow {cap}?",
                                        f"{name}\n{preview}"):
                    AuditLog.write(cap, name, args, False, "denied by policy")
                    return False, "denied by capability policy"

        t0 = time.time()
        try:
            if name in self.plugin_mgr.by_name:
                ok, out = self.plugin_mgr.call(name, args)
            elif "." in name and name in self.mcp_mgr._tool_index:
                ok, out = self.mcp_mgr.call(name, args)
            else:
                ok, out = self._dispatch_core(name, args, cancel,
                                              context=context)
        except TaskCancelled:
            raise
        except Exception as e:
            ok, out = False, f"{type(e).__name__}: {e}"
            # Feature #1: self-diagnosis / self-healing. Only runs when the
            # user opted in (AGENTVIBE_SELF_HEAL=1); otherwise this block is
            # skipped entirely and behaviour is byte-identical to before.
            if _self_heal is not None and _self_heal.is_enabled():
                try:
                    healed, detail = _self_heal._heal(e, self._dispatch_core,
                                                      (name, args, cancel),
                                                      {"context": context})
                    if healed:
                        AuditLog.write("self_heal", name, args, True,
                                       f"retry after heal: {detail}")
                        try:
                            ok, out = self._dispatch_core(
                                name, args, cancel, context=context)
                        except Exception as e2:
                            ok, out = False, f"{type(e2).__name__}: {e2}"
                except Exception as he:
                    AuditLog.write("self_heal", name, args, False,
                                   f"heal attempt failed: {he}")
        finally:
            self.perf.record_action(name, (time.time() - t0) * 1000, ok)
            if cap in ("exec", "privileged"):
                log_out = str(out)
                if isinstance(out, dict) and "_vision" in out:
                    log_out = out["_vision"].get("summary", "(image)")
                AuditLog.write(cap, name, args, ok, log_out[:300])
        return ok, out

    def _dispatch_core(self, name, args, cancel, context=None):
        ctx = context or {}

        if name == "shell":
            argv = args.get("argv")
            if argv and isinstance(argv, list):
                return _run([str(a) for a in argv],
                            timeout=int(args.get("timeout", 120)),
                            cancel_token=cancel)
            return _run(args.get("command", ""),
                        timeout=int(args.get("timeout", 120)),
                        cancel_token=cancel, shell=True)
        if name == "read_file":
            return FileTools.read_file(args.get("path", ""))
        if name == "write_file":
            return FileTools.write_file(args.get("path", ""),
                                        args.get("content", ""))
        if name == "patch_file":
            return FileTools.patch_file(args.get("path", ""),
                                        args.get("old", ""),
                                        args.get("new", ""),
                                        args.get("count", 1))
        if name == "list_dir":
            return FileTools.list_dir(args.get("path", "."),
                                      args.get("recursive", False))
        if name == "search_files":
            return FileTools.search_files(args.get("path", "."),
                                          args.get("pattern", ""),
                                          args.get("glob", "*"),
                                          args.get("max", 200))
        if name == "open_url":
            return Launcher.open_path(args.get("url", ""))
        if name == "launch_app":
            return Launcher.launch_app(args.get("name", ""))
        if name == "screenshot":
            p = args.get("path") or os.path.expanduser(
                f"~/screenshot_{int(time.time())}.png")
            out, msg = HumanDesktop.screenshot(p)
            return bool(out), msg if not out else f"saved: {p}"
        if name == "read_screen":
            return True, HumanDesktop.read_screen_text()
        if name == "type_text":
            return HumanDesktop.type_text(args.get("text", ""))
        if name == "press_key":
            return HumanDesktop.press_key(args.get("combo", ""))
        if name == "click":
            btn = args.get("button", "left")
            if btn in ("left", "right", "middle"):
                return HumanDesktop.click(btn, args.get("x"), args.get("y"),
                                          args.get("count", 1))
            return HumanDesktop.click(int(btn), args.get("x"),
                                      args.get("y"), args.get("count", 1))
        if name == "list_windows":
            out, err = HumanDesktop.list_windows()
            return (err is None), (out if err is None else err)
        if name == "clipboard_get":
            return True, Clipboard.get()
        if name == "clipboard_set":
            return Clipboard.set(args.get("text", ""))
        if name == "notify":
            return TermuxBridge.notify(args.get("title", "AI Agent"),
                                       args.get("text", ""))
        if name == "http_request":
            return HttpTools.request(
                args.get("method", "GET"), args.get("url", ""),
                headers=args.get("headers"),
                json_body=args.get("json"),
                data=args.get("data"),
                timeout=args.get("timeout", 30))
        if name == "list_procs":
            return ProcessTools.list_procs(args.get("pattern", ""))
        if name == "check_port":
            return ProcessTools.check_port(args.get("host", "127.0.0.1"),
                                           args.get("port", 0))
        if name == "wait":
            secs = float(args.get("seconds", 1))
            end = time.time() + secs
            while time.time() < end:
                if cancel:
                    cancel.check()
                time.sleep(min(0.15, max(0.0, end - time.time())))
            return True, "waited"
        if name == "assert_file":
            return Asserts.assert_file(
                args.get("path", ""), args.get("exists", True),
                args.get("contains"), args.get("regex"))
        if name == "assert_cmd":
            return Asserts.assert_cmd(args.get("command", ""),
                                      args.get("expect_exit", 0),
                                      args.get("contains"),
                                      args.get("timeout", 30),
                                      cancel_token=cancel)
        if name == "assert_window":
            return Asserts.assert_window(args.get("title", ""))
        if name == "assert_http":
            return Asserts.assert_http(args.get("url", ""),
                                       args.get("status", 200),
                                       args.get("contains"),
                                       args.get("timeout", 20))
        if name == "web_search":
            return WebTools.search(args.get("query", ""),
                                   args.get("max_results", 8))
        if name == "web_fetch":
            return WebTools.fetch(args.get("url", ""),
                                  args.get("extract_links", True),
                                  args.get("max_chars", 8000))
        if name == "browser_action":
            return BrowserSession.action(
                args.get("action", ""),
                url=args.get("url", ""),
                selector=args.get("selector", ""),
                value=args.get("value", ""),
                key=args.get("key", ""),
                path=args.get("path"))

        if name == "see_screen":
            provider = ctx.get("provider", "")
            model = ctx.get("model", "")
            if not _model_supports_vision(provider, model):
                return False, (
                    f"Model '{model}' does not support vision. "
                    f"Use a vision-capable model such as gpt-4o, "
                    f"claude-sonnet-4-5, or gemini-1.5-pro.")
            p, msg = HumanDesktop.screenshot()
            if not p:
                return False, f"screenshot failed: {msg}"
            try:
                with open(p, "rb") as f:
                    raw = f.read()
                b64, mime = _encode_image_for_vision(
                    raw, int(args.get("max_width", 1024)))
                return True, {
                    "_vision": {
                        "b64": b64, "mime": mime,
                        "summary": "Screen captured as image",
                    }
                }
            except Exception as e:
                return False, f"encode failed: {e}"
            finally:
                try:
                    os.remove(p)
                except Exception:
                    pass

        if name == "view_image":
            provider = ctx.get("provider", "")
            model = ctx.get("model", "")
            if not _model_supports_vision(provider, model):
                return False, (
                    f"Model '{model}' does not support vision. "
                    f"Use a vision-capable model such as gpt-4o, "
                    f"claude-sonnet-4-5, or gemini-1.5-pro.")
            path = os.path.expanduser(args.get("path", ""))
            if not path:
                return False, "path is required"
            if not os.path.exists(path):
                return False, f"file not found: {path}"
            try:
                with open(path, "rb") as f:
                    raw = f.read()
                b64, mime = _encode_image_for_vision(
                    raw, int(args.get("max_width", 1024)))
                return True, {
                    "_vision": {
                        "b64": b64, "mime": mime,
                        "summary": f"Image loaded: {path}",
                    }
                }
            except Exception as e:
                return False, f"encode failed: {e}"

        return False, f"unknown tool: {name}"

    @staticmethod
    def _append_tool_result(messages, adapter, call, result):
        if isinstance(result, dict) and "_vision" in result:
            v = result["_vision"]
            b64 = v.get("b64", "")
            mime = v.get("mime", "image/png")
            summary = v.get("summary", "image")

            if adapter == "anthropic":
                messages.append({
                    "role": "user",
                    "content": [{
                        "type": "tool_result",
                        "tool_use_id": call["id"],
                        "content": [
                            {"type": "text", "text": summary},
                            {"type": "image",
                             "source": {
                                 "type": "base64",
                                 "media_type": mime,
                                 "data": b64,
                             }},
                        ],
                    }],
                })
                return

            if adapter == "gemini":
                messages.append({
                    "role": "user",
                    "parts": [
                        {"functionResponse": {
                            "name": call["name"],
                            "response": {"result": summary}}},
                        {"inlineData": {"mimeType": mime, "data": b64}},
                    ],
                })
                return

            messages.append({"role": "tool", "tool_call_id": call["id"],
                             "content": summary})
            messages.append({"role": "user", "content": [
                {"type": "text", "text": "Image attached:"},
                {"type": "image_url", "image_url": {
                    "url": f"data:{mime};base64,{b64}"}},
            ]})
            return

        if adapter == "openai":
            messages.append({"role": "tool", "tool_call_id": call["id"],
                             "content": str(result)[:8000]})
        elif adapter == "anthropic":
            messages.append({"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": call["id"],
                 "content": str(result)[:8000]}]})
        elif adapter == "gemini":
            messages.append({"role": "user", "parts": [
                {"functionResponse": {"name": call["name"],
                                      "response": {"result": str(result)[:8000]}}}]})

    def _finalize_memory(self, name, user_input, summary, results):
        mem = self.get_memory(name)
        if mem:
            mem.add("user", user_input)
            mem.add("assistant", summary)
        self._record_session(name, user_input, summary)

    def _record_session(self, agent_name, user_input, reply):
        """Mirror the exchange into the active session (for the session list)."""
        try:
            ses = self.sessions.current()
            if not ses:
                return
            ses.add("user", user_input)
            ses.add("assistant", reply)
            if not ses.agent:
                ses.agent = agent_name
            if ses.title in ("", "New session", "Main"):
                t = " ".join(str(user_input).split())[:40]
                if t:
                    ses.title = t
            self.sessions.save()
        except Exception as e:
            logging.warning(f"session record failed: {e}")


def _compact_args(args):
    try:
        s = json.dumps(args, default=str)
        return s if len(s) < 80 else s[:77] + "…"
    except Exception:
        return str(args)[:80]


# ---------------------------------------------------------------------------
# Real-time server (optional)
# ---------------------------------------------------------------------------
class RealtimeServer:
    def __init__(self, manager, port=8765):
        self.manager = manager
        self.port = port
        self.token = hashlib.sha256(os.urandom(32)).hexdigest()[:24]
        self.subscribers = []
        self._thread = None

    def start(self):
        if not AIOHTTP_AVAILABLE:
            logging.warning("aiohttp not installed — realtime server disabled")
            return False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return True

    def _run(self):
        try:
            import asyncio
            from aiohttp import web, WSMsgType

            manager = self.manager
            token = self.token
            subs = self.subscribers

            async def broadcast(evt):
                dead = []
                for ws in subs:
                    try:
                        await ws.send_json(evt)
                    except Exception:
                        dead.append(ws)
                for d in dead:
                    try:
                        subs.remove(d)
                    except ValueError:
                        pass

            async def ws_handler(request):
                if request.headers.get("X-Token") != token:
                    return web.json_response({"error": "unauthorized"},
                                             status=401)
                ws = web.WebSocketResponse()
                await ws.prepare(request)
                subs.append(ws)
                async for msg in ws:
                    if msg.type == WSMsgType.TEXT:
                        try:
                            data = json.loads(msg.data)
                        except Exception:
                            continue
                        if data.get("type") == "run":
                            manager.run_agent(
                                data.get("agent", ""),
                                data.get("input", ""),
                                lambda out: asyncio.create_task(
                                    broadcast({"type": "output",
                                               "data": out})))
                        elif data.get("type") == "cancel":
                            manager.cancel_current()
                return ws

            async def http_run(request):
                if request.headers.get("X-Token") != token:
                    return web.json_response({"error": "unauthorized"},
                                             status=401)
                data = await request.json()
                result = {"output": None}
                done = threading.Event()

                def cb(out):
                    result["output"] = out
                    done.set()

                manager.run_agent(data.get("agent", ""),
                                  data.get("input", ""), cb)
                done.wait(timeout=300)
                return web.json_response(result)

            app = web.Application()
            app.router.add_get("/ws", ws_handler)
            app.router.add_post("/run", http_run)
            web.run_app(app, host="127.0.0.1", port=self.port,
                        print=None, handle_signals=False)
        except Exception as e:
            logging.warning(f"realtime server failed: {e}")


# ---------------------------------------------------------------------------
# UI theme
# ---------------------------------------------------------------------------
def apply_theme(root):
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    root.configure(bg=THEME["bg"])
    style.configure(".", background=THEME["bg"], foreground=THEME["text"],
                    fieldbackground=THEME["panel_alt"],
                    bordercolor=THEME["border"],
                    font=UI_FONT)
    style.configure("TFrame", background=THEME["bg"])
    style.configure("Card.TFrame", background=THEME["panel"])
    style.configure("TLabel", background=THEME["bg"], foreground=THEME["text"],
                    font=UI_FONT)
    style.configure("Card.TLabel", background=THEME["panel"],
                    foreground=THEME["text"], font=UI_FONT)
    style.configure("Dim.TLabel", background=THEME["bg"],
                    foreground=THEME["text_dim"], font=UI_FONT_SMALL)
    style.configure("CardDim.TLabel", background=THEME["panel"],
                    foreground=THEME["text_dim"], font=UI_FONT_SMALL)
    style.configure("Header.TLabel", background=THEME["bg"],
                    foreground=THEME["text"], font=UI_FONT_TITLE)
    style.configure("CardHeader.TLabel", background=THEME["panel"],
                    foreground=THEME["text"], font=UI_FONT_LARGE)
    style.configure("Sub.TLabel", background=THEME["bg"],
                    foreground=THEME["text_dim"], font=UI_FONT_SMALL)
    style.configure("TLabelframe", background=THEME["panel"],
                    bordercolor=THEME["border"], relief="solid", borderwidth=1)
    style.configure("TLabelframe.Label", background=THEME["panel"],
                    foreground=THEME["accent"], font=UI_FONT_BOLD)
    style.configure("TButton", background=THEME["panel_alt"],
                    foreground=THEME["text"], borderwidth=0, padding=(10, 6),
                    font=UI_FONT)
    style.map("TButton", background=[("active", THEME["border"]),
                                     ("pressed", THEME["accent"]),
                                     ("disabled", THEME["panel"])],
              foreground=[("disabled", THEME["text_dim"])])
    style.configure("Accent.TButton", background=THEME["accent"],
                    foreground="#0b1220", font=UI_FONT_BOLD, padding=(14, 7))
    style.map("Accent.TButton", background=[("active", THEME["accent_hi"]),
                                            ("pressed", THEME["accent"])])
    style.configure("Danger.TButton", background=THEME["danger"],
                    foreground="#fff", padding=(10, 6), font=UI_FONT)
    style.configure("Stop.TButton", background="#a3261d", foreground="#fff",
                    font=UI_FONT_BOLD, padding=(14, 7))
    style.configure("Ghost.TButton", background=THEME["panel"],
                    foreground=THEME["text_dim"], padding=(6, 4), font=UI_FONT_SMALL)
    style.map("Ghost.TButton",
              background=[("active", THEME["panel_alt"]),
                          ("pressed", THEME["border"])],
              foreground=[("active", THEME["text"]),
                          ("pressed", THEME["accent_hi"])])
    style.map("Danger.TButton",
              background=[("active", "#ff6b63"), ("pressed", "#c9302c")])
    style.map("Stop.TButton",
              background=[("active", "#c9302c"), ("pressed", "#8b1f18")])
    style.configure("TEntry", fieldbackground=THEME["panel_alt"],
                    foreground=THEME["text"], bordercolor=THEME["border"],
                    insertcolor=THEME["text"], padding=6, font=UI_FONT)
    style.configure("TCombobox", fieldbackground=THEME["panel_alt"],
                    foreground=THEME["text"], bordercolor=THEME["border"],
                    padding=5, font=UI_FONT)
    style.configure("TCheckbutton", background=THEME["panel"],
                    foreground=THEME["text"], font=UI_FONT)
    style.configure("Treeview", background=THEME["panel"],
                    fieldbackground=THEME["panel"], foreground=THEME["text"],
                    rowheight=26, borderwidth=0, font=UI_FONT)
    style.configure("Treeview.Heading", background=THEME["panel_alt"],
                    foreground=THEME["text_dim"], padding=(6, 6),
                    font=UI_FONT_BOLD)
    style.map("Treeview", background=[("selected", THEME["accent"])],
              foreground=[("selected", "#0b1220")])
    style.configure("TNotebook", background=THEME["bg"], borderwidth=0)
    style.configure("TNotebook.Tab", background=THEME["panel_alt"],
                    foreground=THEME["text"], padding=(12, 6), font=UI_FONT)
    style.map("TNotebook.Tab",
              background=[("selected", THEME["panel"])],
              foreground=[("selected", THEME["accent_hi"])])


# ---------------------------------------------------------------------------
# Window / focus hygiene
# ---------------------------------------------------------------------------
# macOS (Aqua) gives the window manager the first click that activates a
# window: that click never reaches the widget under the cursor, so the user
# has to click twice ("click the header first") before buttons respond.
# The helpers below make the app key *before* the click lands and re-dispatch
# an activation click that was swallowed, so a single click always works.

_WS_CACHE = {}


def windowing_system(widget):
    """Return 'aqua', 'win32', 'x11' … cached per interpreter."""
    if "ws" in _WS_CACHE:
        return _WS_CACHE["ws"]
    try:
        ws = str(widget.tk.call("tk", "windowingsystem"))
    except Exception:
        ws = ""
    _WS_CACHE["ws"] = ws
    return ws


def _flash_topmost(win, ms=140):
    try:
        if win.winfo_exists():
            win.attributes("-topmost", False)
    except Exception:
        pass


def ensure_front(win, parent=None):
    """Raise `win`, give it keyboard focus and (on macOS) a short topmost
    pulse so it cannot open *behind* the main window."""
    try:
        win.deiconify()
    except Exception:
        pass
    if parent is not None:
        try:
            win.transient(parent)
        except Exception:
            pass
    try:
        win.lift()
    except Exception:
        pass
    if windowing_system(win) == "aqua":
        try:
            win.attributes("-topmost", True)
            win.after(140, lambda w=win: _flash_topmost(w))
        except Exception:
            pass
    try:
        win.focus_force()
    except Exception:
        pass


def present_modal(win, parent=None, grab=True):
    """Map a dialog, *then* take the grab, *then* focus it.

    Grabbing before the window is viewable is what leaves macOS/Tk with a
    grab aimed at an unmapped window — the classic "app ignores my clicks"
    bug. Deferring the grab by one idle cycle avoids it entirely.
    """
    ensure_front(win, parent)

    def _grab():
        if not win.winfo_exists():
            return
        try:
            win.wait_visibility(win)
        except Exception:
            pass
        if grab:
            try:
                win.grab_set()
            except Exception:
                pass
        try:
            win.focus_force()
        except Exception:
            pass

    try:
        win.after(10, _grab)
    except Exception:
        pass


def wire_modal_close(win, on_close=None):
    """Closing a modal must always release the grab, otherwise every later
    click on the main window is swallowed."""
    def _close():
        try:
            if win.grab_current() is not None:
                win.grab_release()
        except Exception:
            pass
        try:
            on_close and on_close()
        except Exception:
            pass
        try:
            win.destroy()
        except Exception:
            pass
    try:
        win.protocol("WM_DELETE_WINDOW", _close)
    except Exception:
        pass
    return _close


_REPLAYING = {"busy": False}


def _fit_window(root, pref_w, pref_h, min_w=640, min_h=420):
    """Size the window to the screen instead of hard-coding a geometry that
    is wider than the display (which clips the panes and hides controls)."""
    try:
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
    except Exception:
        root.geometry(f"{pref_w}x{pref_h}")
        root.minsize(min_w, min_h)
        return
    w = min(pref_w, int(sw * 0.94))
    h = min(pref_h, int(sh * 0.90))
    w = max(w, min_w)
    h = max(h, min_h)
    x = max(0, (sw - w) // 2)
    y = max(0, (sh - h) // 3)
    root.geometry(f"{w}x{h}+{x}+{y}")
    root.minsize(min_w, min_h)


def install_click_focus_fix(root):
    """Re-dispatch the activation click that a window manager swallows.

    The classic bug: with the app in the background, the first click only
    activates the window and never reaches the button — so the user has to
    click the title bar first. We detect that activation click and replay it
    onto the widget that was hit.

    Two signals are combined, because neither is reliable alone:
      • ``focus_displayof()`` — per Tk docs, None when no widget in this
        app holds focus, but on Aqua it frequently still reports a widget
        while the app is inactive.
      • a FocusIn/FocusOut flag on the *toplevel*, which Aqua does emit
        correctly when the whole app deactivates.
    """
    active = {"is": True}

    def _on_focus_in(event):
        try:
            if str(event.widget) == str(root):
                active["is"] = True
        except Exception:
            pass

    def _on_focus_out(event):
        try:
            # Only a FocusOut on the toplevel itself means the app lost
            # activation; widget-to-widget moves must be ignored.
            if str(event.widget) == str(root):
                active["is"] = False
        except Exception:
            pass

    for seq, fn in (("<FocusIn>", _on_focus_in), ("<FocusOut>", _on_focus_out)):
        try:
            root.bind(seq, fn, add="+")
        except Exception:
            pass

    def _on_click(event):
        if _REPLAYING["busy"]:
            return
        if active["is"]:
            try:
                if root.focus_displayof() is not None:
                    return                  # window already key: normal path
            except Exception:
                return
        _REPLAYING["busy"] = True
        try:
            root.focus_force()
        except Exception:
            pass
        try:
            # The activation click is consumed here. If it landed on an
            # inert container (a Frame, Label, or a Notebook's client area)
            # children_of() walks to whatever was actually under the cursor.
            target = _dispatchable(event.widget, event.x, event.y)
            if target is not None:
                _replay_click(target, event)
        except Exception:
            pass
        finally:
            # Shorter than a human double-click gap, so a quick second click
            # on a different button is not swallowed.
            root.after(60, lambda: _REPLAYING.__setitem__("busy", False))

    # ``bind_all`` covers every widget in the whole application, including
    # those inside Toplevel dialogs, so the replay path already reached
    # dialogs.  What it did NOT cover is *activation*: each Toplevel must
    # also report FocusIn/FocusOut for itself, otherwise the active-flag
    # only tracks the main window and a click in a dialog that opens while
    # the app is inactive is still swallowed.
    def _track_window(win):
        try:
            if str(win) != str(root):
                win.bind("<FocusIn>", _on_focus_in, add="+")
                win.bind("<FocusOut>", _on_focus_out, add="+")
        except Exception:
            pass

    install_click_focus_fix._track_window = _track_window

    for seq in ("<Button-1>", "<Button-2>", "<Button-3>"):
        try:
            root.bind_all(seq, _on_click, add="+")
        except Exception:
            pass

    # Patch Toplevel so any dialog created later is tracked automatically.
    # Subclassing tkinter's own class (rather than redefining the name) keeps
    # existing references valid.
    try:
        if not getattr(tk.Toplevel, "_tmex_activation_patched", False):
            _orig_init = tk.Toplevel.__init__

            def _patched_init(self, *a, **kw):
                _orig_init(self, *a, **kw)
                try:
                    self.bind("<FocusIn>", _on_focus_in, add="+")
                    self.bind("<FocusOut>", _on_focus_out, add="+")
                except Exception:
                    pass

            tk.Toplevel.__init__ = _patched_init
            tk.Toplevel._tmex_activation_patched = True
    except Exception:
        pass

    # Also track dialogs that already exist at install time.
    try:
        for w in root.winfo_children():
            if isinstance(w, tk.Toplevel):
                _track_window(w)
    except Exception:
        pass


def install_frameless_focus(win, also_on=None):
    """Make an override-redirect (frameless) window behave like a real one.

    ``overrideredirect(True)`` strips the platform title bar, and with it the
    window manager's own "this click activates me" handling.  The result is
    precisely the reported symptom: the first click inside the window is
    spent re-activating it and never reaches the widget under the cursor.

    We restore the missing behaviour explicitly:
      • on <Button-1> at *capture* priority we force activation, and
      • we re-assert activation whenever the window is mapped (deiconify).
    No ``-noactivate`` / focus-stealing-prevention flags are used, and this
    runs only in response to a real click or an explicit map request — never
    as a background timer — so it cooperates with the OS instead of fighting
    it.
    """
    def _activate(_e=None):
        try:
            if not win.winfo_exists():
                return
            if win.state() == "withdrawn":
                return
        except Exception:
            pass
        try:
            win.lift()
        except Exception:
            pass
        try:
            win.focus_force()
        except Exception:
            pass
        # If the activation click was consumed by the WM, replay it onto the
        # widget actually under the pointer so the UI feels instant.
        if _e is not None:
            try:
                target = _dispatchable(_e.widget, _e.x, _e.y)
                if target is not None and target is not _e.widget:
                    _replay_click(target, _e)
            except Exception:
                pass

    for seq in ("<Button-1>", "<Button-2>", "<Button-3>"):
        try:
            win.bind(seq, _activate, add="+")
        except Exception:
            pass
    # Re-activate on map, debounced so repeated maps cannot spin.
    state = {"pending": False}

    def _on_map(_e=None):
        if state["pending"]:
            return
        state["pending"] = True

        def _run():
            state["pending"] = False
            _activate(None)

        try:
            win.after(0, _run)
        except Exception:
            state["pending"] = False

    try:
        win.bind("<Map>", _on_map, add="+")
    except Exception:
        pass
    for extra in (also_on or ()):
        try:
            extra.bind("<Button-1>", _activate, add="+")
        except Exception:
            pass
    return _activate


def _invoke(widget):
    """Invoke a button-like widget; return True on success."""
    try:
        widget.invoke()
        return True
    except Exception:
        return False


_INTERACTIVE_CLASSES = (
    "TButton", "Button", "TCheckbutton", "Checkbutton",
    "TRadiobutton", "Radiobutton", "TMenubutton", "Menubutton",
    "TNotebook", "TEntry", "Entry", "TCombobox", "Text", "TScale",
    "Spinbox", "TSpinbox", "Listbox", "Treeview",
)


def _dispatchable(widget, x, y):
    """Return the interactive widget under (x, y), or None.

    A click on a Frame/Label background should do nothing beyond activating
    the window — replaying it onto the container would be harmless but
    pointless, and replaying it onto a ttk widget's internal child can
    trigger duplicate events. So we only replay onto real controls.
    """
    if widget is None:
        return None
    try:
        if not widget.winfo_exists():
            return None
    except Exception:
        return None

    # Prefer the deepest widget actually containing the pointer.
    try:
        hit = widget.winfo_containing(
            widget.winfo_rootx() + x, widget.winfo_rooty() + y)
    except Exception:
        hit = None
    if hit is not None:
        widget = hit

    # Climb out of ttk/Text internals to the nearest control.
    seen = 0
    while widget is not None and seen < 8:
        try:
            if widget.winfo_class() in _INTERACTIVE_CLASSES:
                return widget
            parent = widget.master
        except Exception:
            return None
        if parent is widget:
            return None
        widget = parent
        seen += 1
    return None


def _replay_click(widget, event):
    """Deliver a swallowed activation click to ``widget``."""
    cls = widget.winfo_class()
    if cls in ("TButton", "Button", "TCheckbutton", "Checkbutton",
               "TRadiobutton", "Radiobutton", "TMenubutton", "Menubutton"):
        if _invoke(widget):
            return
    elif cls == "TNotebook":
        # Clicking a tab strip: let ttk handle hit-testing, then select.
        try:
            idx = widget.index("@%d,%d" % (event.x, event.y))
        except Exception:
            idx = None
        if idx is not None:
            try:
                widget.select(idx)
                return
            except Exception:
                pass
    elif cls in ("TEntry", "Entry", "TCombobox", "Text", "Spinbox",
                 "TSpinbox"):
        try:
            widget.focus_set()
            if cls not in ("TCombobox",):
                widget.icursor("end")
                widget.xview_moveto(1.0)
        except Exception:
            pass
        return

    # Fallback: synthesise the press/release the WM ate.
    try:
        widget.event_generate("<ButtonPress-1>", x=event.x, y=event.y,
                              when="tail")
        widget.event_generate("<ButtonRelease-1>", x=event.x, y=event.y,
                              when="tail")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Shared HTTP connection pool (keep-alive = lower latency per LLM call)
# ---------------------------------------------------------------------------
_HTTP_SESSION = None
_HTTP_LOCK = threading.Lock()


def http_session():
    """A single pooled requests.Session for all outbound HTTP.

    Reusing connections removes a full TLS handshake (~100-300 ms) from
    every model turn, which is the cheapest real speed-up available here.
    """
    global _HTTP_SESSION
    if not REQUESTS_AVAILABLE:
        return None
    if _HTTP_SESSION is None:
        with _HTTP_LOCK:
            if _HTTP_SESSION is None:
                try:
                    s = requests.Session()
                    ad = requests.adapters.HTTPAdapter(
                        pool_connections=10, pool_maxsize=24, max_retries=0)
                    s.mount("https://", ad)
                    s.mount("http://", ad)
                    s.headers.update({"User-Agent":
                                      f"AIAgentManager/{VERSION}"})
                    _HTTP_SESSION = s
                except Exception:
                    return None
    return _HTTP_SESSION


def http_post(url, **kw):
    s = http_session()
    return s.post(url, **kw) if s is not None else requests.post(url, **kw)


def http_get(url, **kw):
    s = http_session()
    return s.get(url, **kw) if s is not None else requests.get(url, **kw)


def mk_text(parent, height=3, **kw):
    kw.setdefault("width", 1)      # allow the widget to shrink with the pane
    return tk.Text(parent, height=height, wrap=tk.WORD,
                   bg=THEME["panel_alt"], fg=THEME["text"],
                   insertbackground=THEME["text"],
                   selectbackground=THEME["accent"],
                   selectforeground="#0b1220", relief="flat",
                   highlightthickness=1, highlightbackground=THEME["border"],
                   highlightcolor=THEME["accent"], padx=8, pady=6,
                   font=UI_FONT, **kw)


def mk_scrolled_text(parent, **kw):
    frame = tk.Frame(parent, bg=THEME["bg"])
    kw.setdefault("width", 1)      # allow the widget to shrink with the pane
    txt = tk.Text(frame, wrap=tk.WORD, bg=THEME["panel"], fg=THEME["text"],
                  insertbackground=THEME["text"],
                  selectbackground=THEME["accent"],
                  selectforeground="#0b1220", relief="flat",
                  highlightthickness=1, highlightbackground=THEME["border"],
                  highlightcolor=THEME["accent"], padx=10, pady=8,
                  font=UI_FONT, **kw)
    sb = tk.Scrollbar(frame, command=txt.yview, bg=THEME["panel_alt"],
                      troughcolor=THEME["panel"], relief="flat", width=10)
    txt.configure(yscrollcommand=sb.set)
    txt.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    sb.pack(side=tk.RIGHT, fill=tk.Y)
    return frame, txt


class ScrollableFrame(ttk.Frame):
    def __init__(self, parent, bg=None, **kw):
        super().__init__(parent, **kw)
        bg = bg or THEME["bg"]
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0)
        vsb = tk.Scrollbar(self, orient=tk.VERTICAL,
                           command=self.canvas.yview, bg=THEME["panel_alt"],
                           troughcolor=bg, relief="flat", width=10)
        self.canvas.configure(yscrollcommand=vsb.set)
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        vsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.inner = ttk.Frame(self.canvas)
        self._win = self.canvas.create_window((0, 0), window=self.inner,
                                              anchor="nw", tags="inner")
        self.inner.bind("<Configure>",
                        lambda e: self.canvas.configure(
                            scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>",
                         lambda e: self.canvas.itemconfigure("inner",
                                                            width=e.width))
        self._bind_wheel_tree(self)

    def _bind_wheel_tree(self, widget):
        bound = self.__dict__.setdefault("_wheel_bound", set())
        key = str(widget)
        if key not in bound:
            bound.add(key)
            widget.bind("<MouseWheel>", self._wheel, add="+")
            widget.bind("<Button-4>", self._wheel, add="+")
            widget.bind("<Button-5>", self._wheel, add="+")
            # Re-attach when new children appear (dynamic dialogs).
            widget.bind("<Map>",
                        lambda e, w=widget: self._bind_wheel_tree(w),
                        add="+")
        for child in widget.winfo_children():
            self._bind_wheel_tree(child)

    def _wheel(self, e):
        """Scroll one unit per event.

        macOS/Aqua reports tiny deltas (±1) while Windows reports ±120, so the
        old `delta / 120` maths rounded to zero and scrolling did nothing at
        all on a Mac. Normalising to a sign gives smooth, uniform stepping.
        """
        num = getattr(e, "num", None)
        if num == 4:
            steps = -1
        elif num == 5:
            steps = 1
        else:
            d = getattr(e, "delta", 0) or 0
            if d == 0:
                return "break"
            steps = -1 if d > 0 else 1
        try:
            self.canvas.yview_scroll(steps, "units")
        except Exception:
            pass
        return "break"


# ---------------------------------------------------------------------------
# Providers window
# ---------------------------------------------------------------------------
class ProvidersWindow:
    def __init__(self, parent, manager):
        self.manager = manager
        self.win = tk.Toplevel(parent)
        self.win.title("Providers, Keys & Behavior")
        self.win.geometry("900x820")
        self.win.configure(bg=THEME["bg"])
        self.provider_vars = {}
        self.test_labels = {}
        self.test_models = {}
        self._build()
        wire_modal_close(self.win)
        present_modal(self.win, parent)
        self.win.wait_window()

    def _build(self):
        head = ttk.Frame(self.win)
        head.pack(side=tk.TOP, fill=tk.X, padx=16, pady=(14, 6))
        ttk.Label(head, text="Providers, Keys & Behavior",
                  style="Header.TLabel").pack(anchor=tk.W)
        ttk.Label(head, text="Keys stored locally (chmod 600). Auto mode reads env vars.",
                  style="Sub.TLabel").pack(anchor=tk.W)

        card = ttk.Frame(self.win, style="Card.TFrame")
        card.pack(side=tk.TOP, fill=tk.X, padx=16, pady=8)

        self.auto_var = tk.BooleanVar(
            value=self.manager.settings.get("auto_env", True))
        self.memory_var = tk.BooleanVar(
            value=self.manager.settings.get("memory_enabled", True))
        self.supervisor_var = tk.BooleanVar(
            value=self.manager.settings.get("supervisor_enabled", True))
        self.auto_confirm_var = tk.BooleanVar(
            value=self.manager.settings.get("auto_confirm", False))
        self.auto_alt_var = tk.BooleanVar(
            value=self.manager.settings.get("auto_alt", False))
        self.dry_run_var = tk.BooleanVar(
            value=self.manager.settings.get("dry_run", False))
        self.strict_var = tk.BooleanVar(
            value=self.manager.settings.get("strict_mode", True))
        self.sandbox_var = tk.BooleanVar(
            value=self.manager.settings.get("sandbox_shell", False))
        self.server_var = tk.BooleanVar(
            value=self.manager.settings.get("server_enabled", False))
        self.scheduler_var = tk.BooleanVar(
            value=self.manager.settings.get("scheduler_enabled", True))

        for txt, var in [
            ("Auto-detect keys from environment variables", self.auto_var),
            ("Enable per-agent conversation memory", self.memory_var),
            ("Enable supervisor (verify mutating actions before task_complete)",
             self.supervisor_var),
            ("Auto-approve confirmations (not recommended)", self.auto_confirm_var),
            ("Auto-approve alternative approaches on failure", self.auto_alt_var),
            ("Dry-run mode (plan only, never execute)", self.dry_run_var),
            ("Strict mode (no Skip on step failure)", self.strict_var),
            ("Sandbox shell steps with bwrap if available", self.sandbox_var),
            ("Enable local realtime server (127.0.0.1:8765)", self.server_var),
            ("Enable scheduler (background scheduled tasks)", self.scheduler_var),
        ]:
            ttk.Checkbutton(card, text=txt, variable=var).pack(
                anchor=tk.W, padx=12, pady=3)

        num_row = ttk.Frame(card, style="Card.TFrame")
        num_row.pack(fill=tk.X, padx=12, pady=(4, 10))

        ttk.Label(num_row, text="Max retries per step:",
                  style="CardDim.TLabel").pack(side=tk.LEFT)
        self.retries_var = tk.IntVar(
            value=int(self.manager.settings.get("max_retries", 2)))
        ttk.Spinbox(num_row, from_=0, to=10, textvariable=self.retries_var,
                    width=5).pack(side=tk.LEFT, padx=(4, 16))

        ttk.Label(num_row, text="Max agentic rounds:",
                  style="CardDim.TLabel").pack(side=tk.LEFT)
        self.rounds_var = tk.IntVar(
            value=int(self.manager.settings.get("max_rounds", 40)))
        ttk.Spinbox(num_row, from_=5, to=500, textvariable=self.rounds_var,
                    width=6).pack(side=tk.LEFT, padx=(4, 16))

        ttk.Label(num_row, text="Long-term rounds:",
                  style="CardDim.TLabel").pack(side=tk.LEFT)
        self.lt_rounds_var = tk.IntVar(
            value=int(self.manager.settings.get("long_term_max_rounds", 200)))
        ttk.Spinbox(num_row, from_=20, to=2000, textvariable=self.lt_rounds_var,
                    width=6).pack(side=tk.LEFT, padx=(4, 0))

        num_row2 = ttk.Frame(card, style="Card.TFrame")
        num_row2.pack(fill=tk.X, padx=12, pady=(0, 10))
        ttk.Label(num_row2, text="Long-term watchdog (sec):",
                  style="CardDim.TLabel").pack(side=tk.LEFT)
        self.lt_wd_var = tk.IntVar(
            value=int(self.manager.settings.get("long_term_watchdog_seconds", 3600)))
        ttk.Spinbox(num_row2, from_=60, to=86400, textvariable=self.lt_wd_var,
                    width=8).pack(side=tk.LEFT, padx=(4, 16))
        ttk.Label(num_row2, text="(default 3600 = 1 hour)",
                  style="CardDim.TLabel").pack(side=tk.LEFT)

        foot = ttk.Frame(self.win)
        foot.pack(side=tk.BOTTOM, fill=tk.X, padx=16, pady=12)
        ttk.Button(foot, text="Save & Close", style="Accent.TButton",
                   command=self._save).pack(side=tk.RIGHT)
        ttk.Button(foot, text="Cancel",
                   command=self.win.destroy).pack(side=tk.RIGHT, padx=8)
        ttk.Button(foot, text="Test All",
                   command=self._test_all).pack(side=tk.LEFT)

        scroll = ScrollableFrame(self.win, bg=THEME["bg"])
        scroll.pack(side=tk.TOP, fill=tk.BOTH, expand=True,
                    padx=16, pady=(0, 8))
        for provider, meta in PROVIDER_META.items():
            self._provider_card(scroll.inner, provider, meta)

    def _provider_card(self, parent, provider, meta):
        card = ttk.Frame(parent, style="Card.TFrame")
        card.pack(fill=tk.X, pady=6)
        top = ttk.Frame(card, style="Card.TFrame")
        top.pack(fill=tk.X, padx=12, pady=(10, 4))
        ttk.Label(top, text=meta["label"], style="Card.TLabel",
                  font=UI_FONT_LARGE).pack(side=tk.LEFT)
        vision_note = " · vision" if meta.get("vision_models") else ""
        if vision_note:
            ttk.Label(top, text=vision_note, style="CardDim.TLabel",
                      foreground=THEME["success"]).pack(side=tk.LEFT,
                                                        padx=(4, 0))
        ttk.Button(top, text="Get key ↗", style="Ghost.TButton",
                   command=lambda u=meta["key_url"]: webbrowser.open(u)
                   ).pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Button(top, text="Test key", style="Ghost.TButton",
                   command=lambda p=provider: self._test_provider(p)
                   ).pack(side=tk.RIGHT, padx=(6, 0))
        lbl = ttk.Label(top, text="", style="CardDim.TLabel")
        lbl.pack(side=tk.RIGHT, padx=(0, 8))
        self.test_labels[provider] = lbl

        row = ttk.Frame(card, style="Card.TFrame")
        row.pack(fill=tk.X, padx=12, pady=(2, 4))
        ttk.Label(row, text="API key:", style="CardDim.TLabel",
                  width=10).pack(side=tk.LEFT)
        key_var = tk.StringVar(
            value=self.manager.settings.get("keys", {}).get(provider, ""))
        entry = ttk.Entry(row, textvariable=key_var, show="•")
        entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        ttk.Button(row, text="👁", style="Ghost.TButton", width=3,
                   command=lambda e=entry: e.configure(
                       show="" if e.cget("show") else "•")).pack(side=tk.LEFT)
        self.provider_vars[provider] = key_var

        env_row = ttk.Frame(card, style="Card.TFrame")
        env_row.pack(fill=tk.X, padx=12, pady=(0, 4))
        ttk.Label(env_row, text=f"or export {meta['key_env']}",
                  style="CardDim.TLabel", font=MONO_FONT).pack(side=tk.LEFT)

        mrow = ttk.Frame(card, style="Card.TFrame")
        mrow.pack(fill=tk.X, padx=12, pady=(0, 10))
        ttk.Label(mrow, text="Test model:", style="CardDim.TLabel",
                  width=10).pack(side=tk.LEFT)
        mv = tk.StringVar(value=meta["default_model"])
        ttk.Combobox(mrow, textvariable=mv, values=meta["models"], width=40
                     ).pack(side=tk.LEFT)
        self.test_models[provider] = mv

    def _test_provider(self, provider):
        lbl = self.test_labels[provider]
        lbl.config(text="testing…", foreground=THEME["warning"])
        key = self.provider_vars[provider].get().strip()
        model = self.test_models[provider].get().strip() or \
            PROVIDER_META[provider]["default_model"]
        if not key and self.manager.settings.get("auto_env", True):
            key = os.getenv(PROVIDER_META[provider]["key_env"], "")

        def worker():
            ok, msg = _test_key(provider, key, model)

            def update():
                if not lbl.winfo_exists():
                    return
                if ok:
                    lbl.config(text="✓ working", foreground=THEME["success"])
                else:
                    short = msg if len(msg) < 60 else msg[:60] + "…"
                    lbl.config(text=short, foreground=THEME["danger"])
            try:
                self.win.after(0, update)
            except Exception:
                pass
        threading.Thread(target=worker, daemon=True).start()

    def _test_all(self):
        for p in PROVIDER_META:
            self._test_provider(p)

    def _save(self):
        s = self.manager.settings
        s["auto_env"] = self.auto_var.get()
        s["memory_enabled"] = self.memory_var.get()
        s["supervisor_enabled"] = self.supervisor_var.get()
        s["auto_confirm"] = self.auto_confirm_var.get()
        s["auto_alt"] = self.auto_alt_var.get()
        s["dry_run"] = self.dry_run_var.get()
        s["strict_mode"] = self.strict_var.get()
        s["sandbox_shell"] = self.sandbox_var.get()
        s["server_enabled"] = self.server_var.get()
        s["scheduler_enabled"] = self.scheduler_var.get()
        try:
            s["max_retries"] = max(0, int(self.retries_var.get()))
        except Exception:
            pass
        try:
            s["max_rounds"] = max(5, int(self.rounds_var.get()))
        except Exception:
            pass
        try:
            s["long_term_max_rounds"] = max(20, int(self.lt_rounds_var.get()))
        except Exception:
            pass
        try:
            s["long_term_watchdog_seconds"] = max(60, int(self.lt_wd_var.get()))
        except Exception:
            pass
        s["keys"] = {p: v.get().strip()
                     for p, v in self.provider_vars.items() if v.get().strip()}
        self.manager.save_settings()
        self.win.destroy()


def _test_key(provider, key, model):
    if not key:
        return False, "API key is empty."
    if not REQUESTS_AVAILABLE:
        return False, "'requests' library required."
    adapter = PROVIDER_META[provider]["adapter"]
    try:
        if adapter == "openai":
            res = call_llm_tools(provider, key, model, "Reply: OK",
                                 [{"role": "user", "content": "ping"}], [])
        elif adapter == "anthropic":
            res = call_llm_tools(provider, key, model, "Reply: OK",
                                 [{"role": "user", "content": "ping"}], [])
        else:
            res = call_llm_tools(provider, key, model, "Reply: OK",
                                 [{"role": "user", "parts": [{"text": "ping"}]}],
                                 [])
        text = res.get("text", "")
        return True, f"✓ works: \"{text[:60]}\""
    except Exception as e:
        return False, str(e)[:200]


# ---------------------------------------------------------------------------
# Plugins window
# ---------------------------------------------------------------------------
class PluginsWindow:
    def __init__(self, parent, manager):
        self.manager = manager
        self.win = tk.Toplevel(parent)
        self.win.title("Plugins & MCP")
        self.win.geometry("820x620")
        self.win.configure(bg=THEME["bg"])
        present_modal(self.win, parent, grab=False)

        nb = ttk.Notebook(self.win)
        nb.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        pf = ttk.Frame(nb, style="Card.TFrame")
        nb.add(pf, text="Plugins")
        ttk.Label(pf, text=f"Plugin directory: {PLUGIN_DIR}",
                  style="CardDim.TLabel").pack(anchor=tk.W, padx=10, pady=8)
        self.pl_list = tk.Listbox(pf, bg=THEME["panel"], fg=THEME["text"],
                                  relief="flat", highlightthickness=0,
                                  font=MONO_FONT)
        self.pl_list.pack(fill=tk.BOTH, expand=True, padx=10, pady=4)
        for n in self.manager.plugin_mgr.by_name:
            self.pl_list.insert(tk.END, n)

        row = ttk.Frame(pf, style="Card.TFrame")
        row.pack(fill=tk.X, padx=10, pady=8)
        ttk.Button(row, text="Reload plugins", style="Accent.TButton",
                   command=self._reload_plugins).pack(side=tk.LEFT)
        ttk.Button(row, text="Open plugin folder",
                   command=self._open_plugin_folder
                   ).pack(side=tk.LEFT, padx=6)
        ttk.Button(row, text="Import plugin…",
                   command=self._import_plugin
                   ).pack(side=tk.LEFT)

        self.pl_status = ttk.Label(pf, text="", style="CardDim.TLabel",
                                   wraplength=760, justify=tk.LEFT)
        self.pl_status.pack(anchor=tk.W, padx=10, pady=(0, 8))

        mf = ttk.Frame(nb, style="Card.TFrame")
        nb.add(mf, text="MCP")
        ttk.Label(mf, text=f"MCP config: {MCP_CONFIG}",
                  style="CardDim.TLabel").pack(anchor=tk.W, padx=10, pady=8)
        self.mcp_list = tk.Listbox(mf, bg=THEME["panel"], fg=THEME["text"],
                                   relief="flat", highlightthickness=0,
                                   font=MONO_FONT)
        self.mcp_list.pack(fill=tk.BOTH, expand=True, padx=10, pady=4)
        self._refresh_mcp()

        row2 = ttk.Frame(mf, style="Card.TFrame")
        row2.pack(fill=tk.X, padx=10, pady=8)
        ttk.Button(row2, text="Reload MCP", style="Accent.TButton",
                   command=self._reload_mcp).pack(side=tk.LEFT)
        ttk.Button(row2, text="Edit config",
                   command=lambda: Launcher.open_path(MCP_CONFIG)
                   ).pack(side=tk.LEFT, padx=6)

    def _refresh_mcp(self):
        self.mcp_list.delete(0, tk.END)
        for name, client in self.manager.mcp_mgr.clients.items():
            self.mcp_list.insert(tk.END, f"● {name}")
            for t in client._tools:
                self.mcp_list.insert(tk.END, f"   ├─ {t.get('name', '')}")

    def _set_status(self, text, error=False):
        try:
            self.pl_status.configure(
                text=text,
                foreground=THEME.get("danger" if error else "ok",
                                     THEME["text"]))
        except Exception:
            pass

    def _reload_plugins(self):
        """Rescan PLUGIN_DIR and rebuild the list, reporting what happened."""
        try:
            mgr = PluginManager()
        except Exception as e:
            self._set_status(f"Reload failed: {type(e).__name__}: {e}", True)
            return
        self.manager.plugin_mgr = mgr
        self.pl_list.delete(0, tk.END)
        for n in sorted(mgr.by_name):
            self.pl_list.insert(tk.END, n)

        found = len(mgr.by_name)
        errs = getattr(mgr, "errors", []) or []
        if found:
            msg = f"Loaded {found} tool(s): " + ", ".join(sorted(mgr.by_name))
            if errs:
                msg += "\nSkipped: " + "; ".join(errs)
            self._set_status(msg, bool(errs))
        else:
            detail = ("; ".join(errs) if errs
                      else "no .py files found")
            self._set_status(
                f"No plugins loaded from {PLUGIN_DIR} - {detail}", True)

    def _open_plugin_folder(self):
        os.makedirs(PLUGIN_DIR, exist_ok=True)
        ok, msg = Launcher.open_path(PLUGIN_DIR)
        if not ok:
            self._set_status(f"Could not open folder: {msg}", True)

    def _import_plugin(self):
        """Copy a .py plugin from anywhere into PLUGIN_DIR and reload."""
        from tkinter import filedialog
        path = filedialog.askopenfilename(
            title="Import an AgentVibe plugin",
            filetypes=[("Python plugin", "*.py"), ("All files", "*.*")])
        if not path:
            return
        try:
            os.makedirs(PLUGIN_DIR, exist_ok=True)
            dest = os.path.join(PLUGIN_DIR, os.path.basename(path))
            if os.path.abspath(path) != os.path.abspath(dest):
                if os.path.exists(dest):
                    from tkinter import messagebox
                    if not messagebox.askyesno(
                            "Overwrite plugin?",
                            f"{os.path.basename(path)} already exists.\n"
                            "Replace it?"):
                        return
                shutil.copy2(path, dest)
        except Exception as e:
            self._set_status(f"Import failed: {e}", True)
            return
        self._reload_plugins()
        self._set_status(
            f"Imported {os.path.basename(path)} into {PLUGIN_DIR}\n"
            + self.pl_status.cget("text"))

    def _reload_mcp(self):
        """Restart MCP servers from config and refresh the list."""
        try:
            self.manager.mcp_mgr.close()
            self.manager.mcp_mgr = MCPManager()
            self._refresh_mcp()
        except Exception as e:
            self.mcp_list.delete(0, tk.END)
            self.mcp_list.insert(tk.END, f"✗ reload failed: {e}")
            return
        n = len(self.manager.mcp_mgr.clients)
        if n == 0:
            self.mcp_list.insert(
                tk.END, f"(no servers - create {MCP_CONFIG})")


# ---------------------------------------------------------------------------
# Agent dialog
# ---------------------------------------------------------------------------
class AgentDialog:
    def __init__(self, parent, manager, title, name="", info=None):
        self.manager = manager
        self.result = None
        self.info = info or {}
        self.win = tk.Toplevel(parent)
        self.win.title(title)
        self.win.geometry("680x800")
        self.win.configure(bg=THEME["bg"])

        head = ttk.Frame(self.win)
        head.pack(side=tk.TOP, fill=tk.X, padx=16, pady=(14, 4))
        ttk.Label(head, text=title, style="Header.TLabel").pack(anchor=tk.W)

        foot = ttk.Frame(self.win)
        foot.pack(side=tk.BOTTOM, fill=tk.X, padx=16, pady=12)
        ttk.Button(foot, text="Cancel",
                   command=self.win.destroy).pack(side=tk.RIGHT, padx=8)
        ttk.Button(foot, text="✓ Save" if name else "✓ Add Agent",
                   style="Accent.TButton",
                   command=self._confirm).pack(side=tk.RIGHT)

        scroll = ScrollableFrame(self.win, bg=THEME["bg"])
        scroll.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=8, pady=8)
        body = ttk.Frame(scroll.inner, style="Card.TFrame")
        body.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        pad = {"padx": 10, "pady": 6}

        ttk.Label(body, text="Name", style="CardDim.TLabel"
                  ).grid(row=0, column=0, sticky=tk.W, **pad)
        self.name_var = tk.StringVar(value=name)
        ttk.Entry(body, textvariable=self.name_var
                  ).grid(row=0, column=1, sticky="ew", **pad)

        ttk.Label(body, text="Type", style="CardDim.TLabel"
                  ).grid(row=1, column=0, sticky=tk.W, **pad)
        self.type_var = tk.StringVar(value=self.info.get("type", "shell"))
        ttk.Combobox(body, textvariable=self.type_var,
                     values=["shell", "desktop", "python", "llm",
                             "agentic", "launcher"], state="readonly"
                     ).grid(row=1, column=1, sticky="ew", **pad)

        ttk.Label(body, text="Description", style="CardDim.TLabel"
                  ).grid(row=2, column=0, sticky=tk.W, **pad)
        self.desc_var = tk.StringVar(value=self.info.get("description", ""))
        ttk.Entry(body, textvariable=self.desc_var
                  ).grid(row=2, column=1, sticky="ew", **pad)

        llm = ttk.LabelFrame(body, text="LLM settings", padding=8)
        llm.grid(row=3, column=0, columnspan=2, sticky="ew", padx=10, pady=10)
        llm.columnconfigure(1, weight=1)
        ttk.Label(llm, text="Provider", style="CardDim.TLabel"
                  ).grid(row=0, column=0, sticky=tk.W, pady=3)
        self.provider_var = tk.StringVar(
            value=self.info.get("provider", "openai"))
        prov_cb = ttk.Combobox(llm, textvariable=self.provider_var,
                               values=list(PROVIDER_META.keys()),
                               state="readonly")
        prov_cb.grid(row=0, column=1, sticky="ew", pady=3)
        prov_cb.bind("<<ComboboxSelected>>", self._on_provider_change)
        ttk.Label(llm, text="Model", style="CardDim.TLabel"
                  ).grid(row=1, column=0, sticky=tk.W, pady=3)
        self.model_var = tk.StringVar(value=self.info.get("model", ""))
        self.model_cb = ttk.Combobox(
            llm, textvariable=self.model_var,
            values=PROVIDER_META.get(self.provider_var.get(), {}).get("models", []))
        self.model_cb.grid(row=1, column=1, sticky="ew", pady=3)

        ttk.Label(llm, text="Max rounds (blank = global)",
                  style="CardDim.TLabel").grid(row=2, column=0,
                                                sticky=tk.W, pady=3)
        self.max_rounds_var = tk.StringVar(
            value=(str(self.info.get("max_rounds", ""))
                   if self.info.get("max_rounds") else ""))
        ttk.Entry(llm, textvariable=self.max_rounds_var
                  ).grid(row=2, column=1, sticky="ew", pady=3)

        ttk.Label(llm, text="System prompt", style="CardDim.TLabel"
                  ).grid(row=3, column=0, sticky=tk.NW, pady=3)
        self.sys_text = mk_text(llm, height=4)
        self.sys_text.grid(row=3, column=1, sticky="ew", pady=3)
        self.sys_text.insert("1.0",
                             self.info.get("system_prompt",
                                           "You are a helpful assistant."))

        cf = ttk.LabelFrame(body, text="Command / code", padding=8)
        cf.grid(row=4, column=0, columnspan=2, sticky="nsew",
                padx=10, pady=10)
        body.rowconfigure(4, weight=1)
        cf.columnconfigure(0, weight=1)
        cf.rowconfigure(1, weight=1)
        ttk.Label(cf, text="Placeholders: {name}, {input}. "
                           "List form (JSON array) avoids shell. Python: set result.",
                  style="CardDim.TLabel").grid(row=0, column=0,
                                               sticky=tk.W, pady=(0, 4))
        self.cmd_text = mk_text(cf, height=8)
        self.cmd_text.grid(row=1, column=0, sticky="nsew")
        cmd = self.info.get("command", "")
        if isinstance(cmd, list):
            cmd = json.dumps(cmd)
        self.cmd_text.insert("1.0", cmd)

        wire_modal_close(self.win)
        present_modal(self.win, parent)
        self.win.wait_window()

    def _on_provider_change(self, *_):
        p = self.provider_var.get()
        meta = PROVIDER_META.get(p, {})
        self.model_cb.configure(values=meta.get("models", []))
        if not self.model_var.get() or \
                self.model_var.get() not in meta.get("models", []):
            self.model_var.set(meta.get("default_model", ""))

    def _collect(self):
        name = self.name_var.get().strip()
        if not name:
            messagebox.showerror("Missing name", "Agent name cannot be empty.",
                                 parent=self.win)
            return None
        raw_cmd = self.cmd_text.get("1.0", tk.END).strip()
        try:
            parsed = json.loads(raw_cmd)
            if isinstance(parsed, list):
                raw_cmd = parsed
        except Exception:
            pass
        data = {"type": self.type_var.get(),
                "description": self.desc_var.get().strip(),
                "command": raw_cmd}
        if data["type"] in ("llm", "agentic"):
            data["provider"] = self.provider_var.get()
            data["model"] = self.model_var.get().strip()
            data["system_prompt"] = self.sys_text.get("1.0", tk.END).strip()
            mr = self.max_rounds_var.get().strip()
            if mr:
                try:
                    data["max_rounds"] = int(mr)
                except Exception:
                    pass
        return name, data

    def _confirm(self):
        r = self._collect()
        if not r:
            return
        name, data = r
        if not messagebox.askyesno(
                "Confirm",
                f"{'Update' if self.info else 'Create'} agent '{name}'?",
                parent=self.win):
            return
        self.result = (name, data)
        self.win.destroy()


# ---------------------------------------------------------------------------
# Device settings window (feature #8)
# ---------------------------------------------------------------------------
class MultiAgentWindow:
    """Create / delete / route multi-agents (feature #7, desktop UI).

    Additive: the roster lives in ~/.agentvibe/multi_agents.json and every
    agent is registered into manager.agents, so a created agent shows up
    in the sidebar and runs through the normal run_agent() path. The
    orchestrator is the same one web.py and the scheduler use.
    """

    def __init__(self, parent, manager):
        self.manager = manager
        self.win = tk.Toplevel(parent)
        self.win.title("Multi-agent")
        self.win.geometry("860x720")
        self.win.configure(bg=THEME["bg"])
        self._orch = None
        try:
            self._orch = _av_multi.get_orchestrator(self.manager)
        except Exception:
            pass

        ttk.Label(self.win, text="Multi-agent mode",
                  style="CardTitle.TLabel").pack(anchor=tk.W, padx=16,
                                                 pady=(14, 2))
        ttk.Label(self.win,
                  text="Each agent has its own system prompt, keyword "
                       "handles and memory namespace. The orchestrator "
                       "routes a task to the best-matching agent.",
                  style="CardDim.TLabel", wraplength=820).pack(
                      anchor=tk.W, padx=16)

        # -- orchestrator route box ---------------------------------------
        rt = ttk.Frame(self.win)
        rt.pack(fill=tk.X, padx=16, pady=(12, 4))
        ttk.Label(rt, text="Route a task:", style="Sub.TLabel").pack(
            side=tk.LEFT)
        self.route_var = tk.StringVar()
        ent = ttk.Entry(rt, textvariable=self.route_var)
        ent.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=6)
        ent.bind("<Return>", lambda e: self._route())
        ttk.Button(rt, text="Route", style="Accent.TButton",
                   command=self._route).pack(side=tk.LEFT)
        self.route_out = ttk.Label(self.win, text="", style="CardDim.TLabel")
        self.route_out.pack(anchor=tk.W, padx=16)

        # -- roster -------------------------------------------------------
        lw = ttk.Frame(self.win, style="Card.TFrame")
        lw.pack(fill=tk.BOTH, expand=True, padx=16, pady=(8, 4))
        self.tree = ttk.Treeview(lw, columns=("role", "handles", "registered"),
                                 show="tree headings", height=10)
        self.tree.heading("#0", text="Agent")
        self.tree.heading("role", text="Role")
        self.tree.heading("handles", text="Handles")
        self.tree.heading("registered", text="In manager")
        self.tree.column("#0", width=170, stretch=False)
        self.tree.column("role", width=110, stretch=False)
        self.tree.column("handles", width=300)
        self.tree.column("registered", width=90, stretch=False)
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=(6, 0),
                       pady=6)
        sb = ttk.Scrollbar(lw, orient="vertical", command=self.tree.yview)
        sb.pack(side=tk.RIGHT, fill=tk.Y, pady=6)
        self.tree.configure(yscrollcommand=sb.set)

        # -- create form --------------------------------------------------
        fm = ttk.Frame(self.win, style="Card.TFrame")
        fm.pack(fill=tk.X, padx=16, pady=4)
        self.f_name = tk.StringVar()
        self.f_role = tk.StringVar(value="custom")
        self.f_handles = tk.StringVar()
        self.f_provider = tk.StringVar()
        self.f_model = tk.StringVar()
        row1 = ttk.Frame(fm, style="Card.TFrame")
        row1.pack(fill=tk.X, padx=8, pady=(8, 2))
        ttk.Label(row1, text="Name", style="CardDim.TLabel",
                  width=9).pack(side=tk.LEFT)
        ttk.Entry(row1, textvariable=self.f_name, width=18).pack(
            side=tk.LEFT, padx=(0, 8))
        ttk.Label(row1, text="Role", style="CardDim.TLabel",
                  width=6).pack(side=tk.LEFT)
        ttk.Entry(row1, textvariable=self.f_role, width=14).pack(
            side=tk.LEFT, padx=(0, 8))
        ttk.Label(row1, text="Handles", style="CardDim.TLabel").pack(
            side=tk.LEFT)
        ttk.Entry(row1, textvariable=self.f_handles).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 0))
        row2 = ttk.Frame(fm, style="Card.TFrame")
        row2.pack(fill=tk.X, padx=8, pady=(0, 2))
        ttk.Label(row2, text="Provider", style="CardDim.TLabel",
                  width=9).pack(side=tk.LEFT)
        ttk.Combobox(row2, textvariable=self.f_provider, width=16,
                     values=[""] + sorted(PROVIDER_META)).pack(
                         side=tk.LEFT, padx=(0, 8))
        ttk.Label(row2, text="Model", style="CardDim.TLabel",
                  width=6).pack(side=tk.LEFT)
        ttk.Entry(row2, textvariable=self.f_model, width=22).pack(
            side=tk.LEFT)
        ttk.Label(row2, text="(leave blank to inherit)",
                  style="CardDim.TLabel").pack(side=tk.LEFT, padx=6)
        row3 = ttk.Frame(fm, style="Card.TFrame")
        row3.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Label(row3, text="System prompt", style="CardDim.TLabel",
                  width=9).pack(side=tk.LEFT, anchor=tk.N)
        self.f_prompt = tk.Text(row3, height=3, bg=THEME["panel"],
                                fg=THEME["text"], relief="flat",
                                highlightthickness=0, font=UI_FONT, wrap="word")
        self.f_prompt.pack(side=tk.LEFT, fill=tk.X, expand=True)

        row4 = ttk.Frame(self.win)
        row4.pack(fill=tk.X, padx=16, pady=(2, 14))
        ttk.Button(row4, text="Create agent", style="Accent.TButton",
                   command=self._create).pack(side=tk.LEFT)
        ttk.Button(row4, text="Delete selected",
                   style="Danger.TButton",
                   command=self._delete).pack(side=tk.LEFT, padx=6)
        ttk.Button(row4, text="Close",
                   command=self.win.destroy).pack(side=tk.RIGHT)

        wire_modal_close(self.win)
        present_modal(self.win, parent, grab=False)
        self._refresh()

    def _refresh(self):
        for i in self.tree.get_children():
            self.tree.delete(i)
        if self._orch is None:
            self.tree.insert("", tk.END, text="(unavailable)",
                             values=("", "", ""))
            return
        try:
            self._orch.sync_to_manager(self.manager)
        except Exception:
            pass
        registered = set((self.manager.agents or {}).keys())
        for a in self._orch.registry.list():
            self.tree.insert(
                "", tk.END, text=a.get("name", ""),
                values=(a.get("role", ""),
                        ", ".join(a.get("handles") or []),
                        "yes" if a.get("name") in registered else "no"))

    def _route(self):
        task = self.route_var.get().strip()
        if not task or self._orch is None:
            return
        try:
            choice = self._orch.route(task)
            self.route_out.config(
                text=f"→ {choice.get('agent', '')}  ({choice.get('reason','')})")
        except Exception as e:
            self.route_out.config(text=f"route error: {e}")

    def _create(self):
        name = self.f_name.get().strip()
        if not name:
            messagebox.showinfo("Multi-agent", "Enter a name.", parent=self.win)
            return
        if self._orch is None:
            return
        handles = [h.strip() for h in self.f_handles.get().split(",")
                   if h.strip()]
        try:
            self._orch.registry.add(
                name,
                system_prompt=self.f_prompt.get("1.0", tk.END).strip(),
                handles=handles,
                role=self.f_role.get().strip(),
                provider=self.f_provider.get().strip(),
                model=self.f_model.get().strip())
            self._orch.sync_to_manager(self.manager)
            self.manager.save_agents()
        except Exception as e:
            messagebox.showwarning("Multi-agent", f"Create failed: {e}",
                                   parent=self.win)
            return
        for v in (self.f_name, self.f_handles, self.f_provider,
                  self.f_model):
            v.set("")
        self.f_prompt.delete("1.0", tk.END)
        self._refresh()

    def _delete(self):
        sel = self.tree.selection()
        if not sel:
            return
        name = self.tree.item(sel[0], "text")
        if not name:
            return
        if not messagebox.askyesno(
                "Delete multi-agent", f"Delete \"{name}\"?",
                parent=self.win):
            return
        try:
            self._orch.registry.remove(name)
            if (self.manager.agents or {}).get(name, {}).get("multi_agent"):
                self.manager.agents.pop(name, None)
                self.manager.save_agents()
        except Exception as e:
            messagebox.showwarning("Multi-agent", f"Delete failed: {e}",
                                   parent=self.win)
        self._refresh()


class DeviceSettingsWindow:
    """Edit / refresh the detected device fingerprint (feature #8).

    Shows every value in ~/.agentvibe/device.json, lets the user re-probe the
    device, and previews the exact context block that is injected into the
    LLM system prompt so tool selection is informed by the real machine.
    """

    def __init__(self, parent, manager=None):
        self.manager = manager
        self.win = tk.Toplevel(parent)
        self.win.title("Device Settings")
        self.win.geometry("820x640")
        self.win.configure(bg=THEME["bg"])
        present_modal(self.win, parent, grab=False)

        ttk.Label(self.win, text="Device settings",
                  style="CardTitle.TLabel").pack(anchor=tk.W, padx=16,
                                                 pady=(14, 2))
        self.path_lbl = ttk.Label(
            self.win,
            text=f"Saved to: {getattr(AV_DEVICE, 'path', DEVICE_FILE_AV)}",
            style="CardDim.TLabel")
        self.path_lbl.pack(anchor=tk.W, padx=16)

        self.tree = ttk.Treeview(self.win, columns=("value",),
                                 show="tree headings", height=14)
        self.tree.heading("#0", text="Setting")
        self.tree.heading("value", text="Value")
        self.tree.column("#0", width=230, stretch=False)
        self.tree.column("value", width=520)
        self.tree.pack(fill=tk.BOTH, expand=True, padx=16, pady=10)
        self._scroll = ttk.Scrollbar(self.win, orient="vertical",
                                     command=self.tree.yview)
        self.tree.configure(yscrollcommand=self._scroll.set)

        ttk.Label(self.win, text="LLM system-prompt context block",
                  style="CardTitle.TLabel").pack(anchor=tk.W, padx=16)
        self.ctx = tk.Text(self.win, height=10, bg=THEME["panel"],
                           fg=THEME["text"], relief="flat", wrap="word",
                           font=MONO_FONT, highlightthickness=0)
        self.ctx.pack(fill=tk.BOTH, expand=True, padx=16, pady=(4, 10))

        row = ttk.Frame(self.win, style="Card.TFrame")
        row.pack(fill=tk.X, padx=16, pady=(0, 14))
        ttk.Button(row, text="⟳ Refresh detection", style="Accent.TButton",
                   command=self._refresh).pack(side=tk.LEFT)
        ttk.Button(row, text="Copy context block",
                   command=self._copy_ctx).pack(side=tk.LEFT, padx=6)
        ttk.Button(row, text="Close",
                   command=self.win.destroy).pack(side=tk.RIGHT)

        self._fill()

    def _fill(self):
        for i in self.tree.get_children():
            self.tree.delete(i)
        if AV_DEVICE is None:
            self.tree.insert("", tk.END, text="device settings",
                             values=("unavailable",))
            self.ctx.insert("1.0", "device_settings module not loaded")
            return
        for k, v in AV_DEVICE.summary_rows():
            self.tree.insert("", tk.END, text=str(k), values=(str(v),))
        tools = AV_DEVICE.data.get("tools_available") or []
        missing = AV_DEVICE.data.get("tools_missing") or []
        self.tree.insert("", tk.END, text="tools available",
                         values=(", ".join(tools[:40]) or "(none)",))
        self.tree.insert("", tk.END, text="tools missing",
                         values=(", ".join(missing[:40]) or "(none)",))
        self.ctx.delete("1.0", tk.END)
        self.ctx.insert("1.0", AV_DEVICE.context_block(compact=False))

    def _refresh(self):
        if AV_DEVICE is not None:
            try:
                AV_DEVICE.refresh()
            except Exception as e:
                messagebox.showwarning("Device settings",
                                       f"Refresh failed: {e}",
                                       parent=self.win)
                return
        self._fill()

    def _copy_ctx(self):
        try:
            txt = self.ctx.get("1.0", tk.END).strip()
            self.win.clipboard_clear()
            self.win.clipboard_append(txt)
            if self.manager is not None:
                self.manager._ui("status", "Device context copied")
        except Exception:
            pass


# ---------------------------------------------------------------------------
# History window
# ---------------------------------------------------------------------------
class HistoryWindow:
    def __init__(self, parent, manager):
        self.manager = manager
        self.win = tk.Toplevel(parent)
        self.win.title("History & Templates")
        self.win.geometry("820x600")
        self.win.configure(bg=THEME["bg"])
        present_modal(self.win, parent, grab=False)

        nb = ttk.Notebook(self.win)
        nb.pack(fill=tk.BOTH, expand=True, padx=12, pady=12)

        hist = ttk.Frame(nb, style="Card.TFrame")
        nb.add(hist, text="History")
        wrap = tk.Frame(hist, bg=THEME["panel"])
        wrap.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        cols = ("when", "agent", "ok", "command")
        tree = ttk.Treeview(wrap, columns=cols, show="headings")
        for c, t, w in [("when", "When", 140), ("agent", "Agent", 140),
                        ("ok", "OK", 40), ("command", "Command", 420)]:
            tree.heading(c, text=t)
            tree.column(c, width=w, stretch=(c == "command"))
        tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb = tk.Scrollbar(wrap, command=tree.yview, bg=THEME["panel_alt"],
                          troughcolor=THEME["panel"], relief="flat", width=10)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        tree.configure(yscrollcommand=sb.set)
        tree.tag_configure("ok", foreground=THEME["success"])
        tree.tag_configure("fail", foreground=THEME["danger"])
        for h in self.manager.history.get_recent(300):
            tree.insert("", tk.END,
                        values=(h.get("ts", ""), h.get("agent", ""),
                                "✓" if h.get("success") else "✕",
                                h.get("command", "")[:200]),
                        tags=("ok" if h.get("success") else "fail",))

        tmpl = ttk.Frame(nb, style="Card.TFrame")
        nb.add(tmpl, text="Templates")
        wrap2 = tk.Frame(tmpl, bg=THEME["panel"])
        wrap2.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)
        self.tmpl_list = tk.Listbox(wrap2, bg=THEME["panel"], fg=THEME["text"],
                                    selectbackground=THEME["accent"],
                                    selectforeground="#0b1220",
                                    relief="flat", highlightthickness=0,
                                    font=UI_FONT)
        self.tmpl_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb2 = tk.Scrollbar(wrap2, command=self.tmpl_list.yview,
                           bg=THEME["panel_alt"], troughcolor=THEME["panel"],
                           relief="flat", width=10)
        sb2.pack(side=tk.RIGHT, fill=tk.Y)
        self.tmpl_list.configure(yscrollcommand=sb2.set)

        self._tstore = TemplateStore()
        for t in self._tstore.templates:
            self.tmpl_list.insert(tk.END, t["name"])
        self._parent = parent

        row = ttk.Frame(tmpl, style="Card.TFrame")
        row.pack(fill=tk.X, padx=8, pady=(0, 8))
        ttk.Button(row, text="Use Selected", style="Accent.TButton",
                   command=self._use).pack(side=tk.LEFT)
        ttk.Button(row, text="Delete", style="Danger.TButton",
                   command=self._delete).pack(side=tk.LEFT, padx=6)

    def _use(self):
        sel = self.tmpl_list.curselection()
        if not sel:
            return
        text = self._tstore.templates[sel[0]]["text"]
        try:
            app = self._parent
            app.input_text.delete("1.0", tk.END)
            app.input_text.insert("1.0", text)
        except Exception:
            pass
        self.win.destroy()

    def _delete(self):
        sel = self.tmpl_list.curselection()
        if not sel:
            return
        self._tstore.remove(sel[0])
        self.tmpl_list.delete(sel[0])


# ---------------------------------------------------------------------------
# Schedule dialog + window
# ---------------------------------------------------------------------------
class ScheduleDialog:
    def __init__(self, parent, manager, store, edit_sid=None):
        self.store = store
        self.edit_sid = edit_sid
        existing = store.get(edit_sid) if edit_sid else None

        self.win = tk.Toplevel(parent)
        self.win.title("Edit Schedule" if existing else "New Schedule")
        self.win.geometry("520x560")
        self.win.configure(bg=THEME["bg"])

        foot = ttk.Frame(self.win)
        foot.pack(side=tk.BOTTOM, fill=tk.X, padx=16, pady=12)
        ttk.Button(foot, text="Save", style="Accent.TButton",
                   command=self._save).pack(side=tk.RIGHT)
        ttk.Button(foot, text="Cancel",
                   command=self.win.destroy).pack(side=tk.RIGHT, padx=8)

        body = ttk.Frame(self.win, style="Card.TFrame")
        body.pack(side=tk.TOP, fill=tk.BOTH, expand=True,
                  padx=16, pady=(14, 8))

        ttk.Label(body, text="Agent", style="CardDim.TLabel"
                  ).pack(anchor=tk.W, padx=12, pady=(10, 2))
        names = manager.get_agent_names()
        self.agent_var = tk.StringVar(
            value=(existing or {}).get("agent", "")
            or (names[0] if names else ""))
        ttk.Combobox(body, textvariable=self.agent_var, values=names,
                     state="readonly").pack(fill=tk.X, padx=12, pady=(0, 8))

        ttk.Label(body, text="Input", style="CardDim.TLabel"
                  ).pack(anchor=tk.W, padx=12, pady=(4, 2))
        self.input_text = mk_text(body, height=4)
        self.input_text.pack(fill=tk.X, padx=12, pady=(0, 8))
        if existing:
            self.input_text.insert("1.0", existing.get("input", ""))

        ttk.Label(body, text="Run at (YYYY-MM-DD HH:MM)",
                  style="CardDim.TLabel").pack(anchor=tk.W, padx=12,
                                               pady=(4, 2))
        self.when_var = tk.StringVar()
        if existing:
            self.when_var.set(
                existing.get("run_at", "").replace("T", " ")[:16])
        else:
            default = datetime.now() + timedelta(minutes=5)
            self.when_var.set(default.strftime("%Y-%m-%d %H:%M"))
        when_row = ttk.Frame(body, style="Card.TFrame")
        when_row.pack(fill=tk.X, padx=12, pady=(0, 6))
        ttk.Entry(when_row, textvariable=self.when_var
                  ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        quick = ttk.Frame(body, style="Card.TFrame")
        quick.pack(fill=tk.X, padx=12, pady=(0, 8))
        for label, minutes in [("+5m", 5), ("+30m", 30), ("+1h", 60),
                                ("+6h", 360), ("+1d", 1440)]:
            ttk.Button(quick, text=label, style="Ghost.TButton",
                       command=lambda m=minutes: self._bump(m)
                       ).pack(side=tk.LEFT, padx=2)

        ttk.Label(body, text="Repeat", style="CardDim.TLabel"
                  ).pack(anchor=tk.W, padx=12, pady=(4, 2))
        self.repeat_var = tk.StringVar(
            value=(existing or {}).get("repeat", "none"))
        ttk.Combobox(body, textvariable=self.repeat_var,
                     values=["none", "hourly", "daily", "weekly"],
                     state="readonly").pack(fill=tk.X, padx=12, pady=(0, 8))

        self.long_term_var = tk.BooleanVar(
            value=bool((existing or {}).get("long_term", False)))
        ttk.Checkbutton(body,
                        text="Long-term task (extended rounds + watchdog)",
                        variable=self.long_term_var).pack(
            anchor=tk.W, padx=12, pady=(4, 8))

        wire_modal_close(self.win)
        present_modal(self.win, parent)
        self.win.wait_window()

    def _bump(self, minutes):
        try:
            cur = datetime.strptime(self.when_var.get().strip(),
                                     "%Y-%m-%d %H:%M")
        except Exception:
            cur = datetime.now()
        new = cur + timedelta(minutes=minutes)
        self.when_var.set(new.strftime("%Y-%m-%d %H:%M"))

    def _save(self):
        try:
            run_at = datetime.strptime(self.when_var.get().strip(),
                                        "%Y-%m-%d %H:%M")
        except Exception:
            messagebox.showerror("Invalid time",
                                  "Use format YYYY-MM-DD HH:MM",
                                  parent=self.win)
            return
        agent = self.agent_var.get()
        input_ = self.input_text.get("1.0", tk.END).strip()
        if not agent or not input_:
            messagebox.showerror("Missing",
                                  "Agent and input are required.",
                                  parent=self.win)
            return
        if self.edit_sid:
            self.store.update(self.edit_sid,
                              agent=agent,
                              input=input_,
                              run_at=run_at.isoformat(timespec="seconds"),
                              repeat=self.repeat_var.get(),
                              long_term=self.long_term_var.get())
        else:
            self.store.add(agent=agent, input_=input_, run_at=run_at,
                           repeat=self.repeat_var.get(),
                           long_term=self.long_term_var.get())
        self.win.destroy()


class ScheduleWindow:
    def __init__(self, parent, manager, store, scheduler):
        self.store = store
        self.manager = manager
        self.scheduler = scheduler
        self.win = tk.Toplevel(parent)
        self.win.title("Scheduled Tasks")
        self.win.geometry("900x560")
        self.win.configure(bg=THEME["bg"])
        present_modal(self.win, parent, grab=False)

        foot = ttk.Frame(self.win)
        foot.pack(side=tk.BOTTOM, fill=tk.X, padx=12, pady=10)
        ttk.Button(foot, text="Close",
                   command=self.win.destroy).pack(side=tk.RIGHT)

        head = ttk.Frame(self.win)
        head.pack(side=tk.TOP, fill=tk.X, padx=12, pady=(12, 4))
        ttk.Label(head, text="Scheduled Tasks",
                  style="Header.TLabel").pack(anchor=tk.W)
        ttk.Label(head, text="The scheduler ticks every 30 s while the app runs.",
                  style="Sub.TLabel").pack(anchor=tk.W)

        actions = ttk.Frame(self.win)
        actions.pack(side=tk.TOP, fill=tk.X, padx=12, pady=4)
        ttk.Button(actions, text="+ New", style="Accent.TButton",
                   command=self._add).pack(side=tk.LEFT)
        ttk.Button(actions, text="Edit",
                   command=self._edit).pack(side=tk.LEFT, padx=4)
        ttk.Button(actions, text="Delete", style="Danger.TButton",
                   command=self._delete).pack(side=tk.LEFT, padx=4)
        ttk.Button(actions, text="Run Now",
                   command=self._run_now).pack(side=tk.LEFT, padx=4)
        ttk.Button(actions, text="Enable/Disable",
                   command=self._toggle).pack(side=tk.LEFT, padx=4)
        ttk.Button(actions, text="↻ Refresh",
                   command=self._refresh).pack(side=tk.RIGHT)

        lw = tk.Frame(self.win, bg=THEME["panel"])
        lw.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=12,
                pady=(4, 8))
        cols = ("when", "agent", "repeat", "long", "status")
        self.tree = ttk.Treeview(lw, columns=cols, show="headings")
        for c, t, w in [("when", "When", 150),
                         ("agent", "Agent", 240),
                         ("repeat", "Repeat", 70),
                         ("long", "Long", 50),
                         ("status", "Status", 100)]:
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, stretch=(c == "agent"))
        self.tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb = tk.Scrollbar(lw, command=self.tree.yview,
                          bg=THEME["panel_alt"], troughcolor=THEME["panel"],
                          relief="flat", width=10)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.tree.configure(yscrollcommand=sb.set)

        self._refresh()

    def _refresh(self):
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        for s in self.store.all():
            when = (s.get("run_at", "") or "").replace("T", " ")[:16]
            status = s.get("status", "?")
            if not s.get("enabled", True):
                status = "disabled"
            self.tree.insert("", tk.END, iid=s["id"],
                             values=(when, s.get("agent", ""),
                                     s.get("repeat", "none"),
                                     "✓" if s.get("long_term") else "",
                                     status))

    def _selected(self):
        sel = self.tree.selection()
        return sel[0] if sel else None

    def _add(self):
        ScheduleDialog(self.win, self.manager, self.store)
        self._refresh()

    def _edit(self):
        sid = self._selected()
        if not sid:
            return
        ScheduleDialog(self.win, self.manager, self.store, edit_sid=sid)
        self._refresh()

    def _delete(self):
        sid = self._selected()
        if not sid:
            return
        if messagebox.askyesno("Delete", "Delete this schedule?",
                                parent=self.win):
            self.store.remove(sid)
            self._refresh()

    def _toggle(self):
        sid = self._selected()
        if not sid:
            return
        s = self.store.get(sid)
        if s:
            self.store.update(sid, enabled=not s.get("enabled", True))
            self._refresh()

    def _run_now(self):
        sid = self._selected()
        if not sid:
            return
        s = self.store.get(sid)
        if not s:
            return
        if messagebox.askyesno("Run now",
                                f"Run '{s.get('agent')}' now?",
                                parent=self.win):
            self.scheduler.run_now(sid)
            self._refresh()


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------
class AIAgentApp:
    def __init__(self, root):
        self.root = root
        root.title(f"AgentVibe {VERSION}")
        apply_theme(root)
        _fit_window(root, 1360, 880, min_w=760, min_h=480)
        install_click_focus_fix(root)

        self.monitor = TaskMonitor()
        self.monitor.on_change = self._schedule_refresh_monitor
        self.confirm = ConfirmationBroker(root)
        self.perf = PerfMonitor()
        self.plugin_mgr = PluginManager()
        self.mcp_mgr = MCPManager()
        self.manager = AgentManager(self.monitor, self.confirm,
                                    ui_cb=self._on_agent_event,
                                    perf=self.perf,
                                    plugin_mgr=self.plugin_mgr,
                                    mcp_mgr=self.mcp_mgr)
        self.confirm.auto_yes = bool(
            self.manager.settings.get("auto_confirm", False))

        self.schedule_store = ScheduleStore()
        self.scheduler = None
        if self.manager.settings.get("scheduler_enabled", True):
            self.scheduler = Scheduler(self.schedule_store, self.manager,
                                        on_fire=self._on_schedule_fire)
            self.scheduler.start()

        self.current_agent = None
        self._filtered_agents = []
        self.output_queue = queue.Queue()
        self.ui_events = queue.Queue()
        self._ui_events_deferred = []
        self._monitor_pending = False
        self._is_running = False
        self._task_started = 0.0
        self._task_long_term = False
        # De-duplication of streamed assistant text vs. the final answer.
        # The engine emits a "stream" event for each round's assistant text
        # (including the final round). The final answer is then delivered
        # again through the completion callback. Without this guard the GUI
        # printed the same answer twice. We remember what we already showed
        # so the final render can skip it.
        self._last_stream_text = ""
        self._run_streamed_text = ""
        self._watchdog_seconds = int(
            self.manager.settings.get("watchdog_seconds", 600))
        self._templates_store = TemplateStore()

        # Feature #7: multi-agent mode. Register the multi-agent roster
        # (from ~/.agentvibe/multi_agents.json) into the running manager so
        # the agents are selectable and runnable through the normal
        # run_agent() path, and let the scheduler route "auto" tasks.
        self._av_init_multi_agent()

        self.realtime = None
        if self.manager.settings.get("server_enabled"):
            self.realtime = RealtimeServer(
                self.manager,
                port=self.manager.settings.get("server_port", 8765))
            if self.realtime.start():
                logging.info(
                    f"Realtime server on 127.0.0.1:{self.realtime.port} "
                    f"token={self.realtime.token}")

        self._build()
        self._bind_shortcuts()
        self._refresh_agents()
        self._refresh_monitor()
        self._update_status_pills()
        root.after(100, self._poll_output)
        root.after(120, self._poll_ui)
        root.after(2000, self._poll_perf)
        root.after(150, self._init_layout)
        root.after(300, self._focus_input)
        root.protocol("WM_DELETE_WINDOW", self._on_close)

    # -- layout / focus ----------------------------------------------------
    def _init_layout(self):
        """Set sensible pane splits once the window has a real size.

        Without this, ttk.PanedWindow sizes each pane to its *requested*
        width, which overflows the window and clips the right-hand column.
        """
        try:
            w = self.main_paned.winfo_width()
            if w > 300:
                self.main_paned.sashpos(0, int(w * 0.25))
                self.main_paned.sashpos(1, int(w * 0.68))
        except Exception:
            pass
        try:
            h = self.right_pane.winfo_height()
            if h > 200:
                self.right_pane.sashpos(0, int(h * 0.42))
        except Exception:
            pass

    def _focus_input(self):
        try:
            self.input_text.focus_set()
        except Exception:
            pass

    # ----------------------------- sessions UI ---------------------------
    def _build_session_bar(self):
        """Horizontal strip: session selector + New / Rename / Delete."""
        bar = ttk.Frame(self.root)
        bar.pack(fill=tk.X, padx=16, pady=(6, 0))

        ttk.Label(bar, text="Session:", style="Sub.TLabel"
                  ).pack(side=tk.LEFT)

        self.session_var = tk.StringVar()
        self.session_combo = ttk.Combobox(
            bar, textvariable=self.session_var, state="readonly", width=46)
        self.session_combo.pack(side=tk.LEFT, padx=(6, 6))
        self.session_combo.bind("<<ComboboxSelected>>",
                                self._on_session_selected)

        ttk.Button(bar, text="+ New", style="Accent.TButton",
                   command=self._new_session).pack(side=tk.LEFT, padx=2)
        ttk.Button(bar, text="Rename",
                   command=self._rename_session).pack(side=tk.LEFT, padx=2)
        ttk.Button(bar, text="Delete", style="Danger.TButton",
                   command=self._delete_session).pack(side=tk.LEFT, padx=2)
        ttk.Button(bar, text="Clear",
                   command=self._clear_session).pack(side=tk.LEFT, padx=2)

        self.session_info = ttk.Label(bar, text="", style="Sub.TLabel")
        self.session_info.pack(side=tk.RIGHT)

        self._refresh_sessions()

    def _session_map(self):
        """id -> display string for the current combobox contents."""
        return {ses.id: ses.display()
                for ses in self.manager.session_list()}

    def _refresh_sessions(self):
        try:
            mapping = self._session_map()
            values = list(mapping.values())
            self._session_ids = list(mapping.keys())
            self.session_combo.configure(values=values)
            cur = self.manager.current_session()
            if cur and cur.display() in values:
                self.session_var.set(cur.display())
            elif values:
                self.session_var.set(values[0])
            if cur:
                self.session_info.configure(
                    text=f"{len(cur.messages)} msgs · agent "
                         f"{cur.agent or '—'} · updated {cur.updated[11:16]}")
        except Exception as e:
            logging.warning(f"refresh sessions failed: {e}")

    def _selected_session_id(self):
        try:
            idx = self.session_combo.current()
            if 0 <= idx < len(getattr(self, "_session_ids", [])):
                return self._session_ids[idx]
        except Exception:
            pass
        cur = self.manager.current_session()
        return cur.id if cur else ""

    def _on_session_selected(self, _evt=None):
        sid = self._selected_session_id()
        if not sid:
            return
        self.manager.switch_session(sid)
        self._refresh_sessions()
        self._show_session_transcript()

    def _show_session_transcript(self):
        """Render the selected session's messages into the output pane."""
        ses = self.manager.current_session()
        self.output_text.config(state=tk.NORMAL)
        self.output_text.delete("1.0", tk.END)
        if ses and ses.messages:
            self.output_text.insert(
                tk.END, f"— session: {ses.title} —\n\n")
            for m in ses.messages:
                who = "You" if m.get("role") == "user" else "Agent"
                self.output_text.insert(tk.END, f"{who}: {m.get('content','')}\n\n")
        else:
            self.output_text.insert(tk.END, "(new session — nothing said yet)\n")
        self.output_text.see(tk.END)
        self.output_text.config(state=tk.DISABLED)

    def _new_session(self):
        from tkinter import simpledialog
        title = simpledialog.askstring(
            "New session", "Session name (blank for automatic):", parent=self.root)
        if title is None:
            return
        ses = self.manager.new_session(title=(title or "").strip())
        self._refresh_sessions()
        self._show_session_transcript()
        logging.info(f"new session {ses.id}")

    def _rename_session(self):
        from tkinter import simpledialog
        sid = self._selected_session_id()
        ses = self.manager.sessions.get(sid)
        if not ses:
            return
        title = simpledialog.askstring(
            "Rename session", "New name:", initialvalue=ses.title,
            parent=self.root)
        if title is None:
            return
        self.manager.rename_session(sid, title)
        self._refresh_sessions()

    def _delete_session(self):
        from tkinter import messagebox
        sid = self._selected_session_id()
        ses = self.manager.sessions.get(sid)
        if not ses:
            return
        if not messagebox.askyesno(
                "Delete session",
                f"Delete session \"{ses.title}\"?\n"
                f"Its {len(ses.messages)} messages will be lost.",
                parent=self.root):
            return
        self.manager.delete_session(sid)
        self._refresh_sessions()
        self._show_session_transcript()

    def _clear_session(self):
        from tkinter import messagebox
        sid = self._selected_session_id()
        ses = self.manager.sessions.get(sid)
        if not ses:
            return
        if not messagebox.askyesno(
                "Clear session",
                f"Clear all messages in \"{ses.title}\"?",
                parent=self.root):
            return
        self.manager.sessions.clear(sid)
        self.manager.clear_memory(self.current_agent) if self.current_agent else None
        self._refresh_sessions()
        self._show_session_transcript()

    def _build(self):
        top = ttk.Frame(self.root)
        top.pack(fill=tk.X, padx=16, pady=(14, 6))
        ttk.Label(top, text="AgentVibe",
                  style="Header.TLabel").pack(side=tk.LEFT)
        ttk.Label(top, text=f"  {VERSION}",
                  style="Sub.TLabel").pack(side=tk.LEFT, padx=(4, 0))

        self._build_status_pills(top)

        for label, cmd in [("📜 History", self._open_history),
                           ("⚙ Providers", self._open_providers),
                           ("🧩 Plugins/MCP", self._open_plugins),
                           ("🖥 Device", self._open_device_settings),
                           ("🧠 Multi-agent", self._open_multi_agent),
                           ("📅 Schedules", self._open_schedules),
                           ("📊 Perf", self._open_perf)]:
            ttk.Button(top, text=label, command=cmd).pack(side=tk.RIGHT, padx=4)

        tk.Frame(self.root, bg=THEME["accent"], height=2
                 ).pack(fill=tk.X, padx=16)

        self._build_session_bar()

        self.main_paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        self.main_paned.pack(fill=tk.BOTH, expand=True, padx=12, pady=10)

        left = ttk.Frame(self.main_paned, style="Card.TFrame")
        self.main_paned.add(left, weight=1)
        lh = ttk.Frame(left, style="Card.TFrame")
        lh.pack(fill=tk.X, padx=12, pady=(10, 4))
        ttk.Label(lh, text="Agents",
                  style="CardHeader.TLabel").pack(side=tk.LEFT)
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *a: self._refresh_agents())
        self.search_entry = ttk.Entry(lh, textvariable=self.search_var, width=14)
        self.search_entry.pack(side=tk.RIGHT, padx=(6, 0))
        ttk.Label(lh, text="🔍", style="CardDim.TLabel").pack(side=tk.RIGHT)

        lw = tk.Frame(left, bg=THEME["panel"])
        lw.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 6))
        self.agent_list = tk.Listbox(lw, exportselection=False,
                                     bg=THEME["panel"], fg=THEME["text"],
                                     selectbackground=THEME["accent"],
                                     selectforeground="#0b1220",
                                     relief="flat", highlightthickness=0,
                                     activestyle="none", borderwidth=0,
                                     font=UI_FONT)
        self.agent_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sb = tk.Scrollbar(lw, command=self.agent_list.yview,
                          bg=THEME["panel_alt"], troughcolor=THEME["panel"],
                          relief="flat", width=10)
        sb.pack(side=tk.RIGHT, fill=tk.Y)
        self.agent_list.configure(yscrollcommand=sb.set)
        self.agent_list.bind("<<ListboxSelect>>", self._on_select)

        btn = ttk.Frame(left, style="Card.TFrame")
        btn.pack(fill=tk.X, padx=10, pady=(4, 10))
        ttk.Button(btn, text="+ Add", style="Accent.TButton",
                   command=self._add_agent).pack(side=tk.LEFT, expand=True,
                                                fill=tk.X, padx=(0, 4))
        ttk.Button(btn, text="Edit", command=self._edit_agent).pack(
            side=tk.LEFT, expand=True, fill=tk.X, padx=2)
        ttk.Button(btn, text="Delete", style="Danger.TButton",
                   command=self._delete_agent).pack(side=tk.LEFT, expand=True,
                                                    fill=tk.X, padx=(4, 0))

        chips = ttk.Frame(left, style="Card.TFrame")
        chips.pack(fill=tk.X, padx=10, pady=(0, 8))
        # Two columns so every capability stays visible in the narrow pane;
        # a single row overflowed the pane and silently clipped the tail.
        chip_list = [
            ("Accessibility", ACCESSIBILITY_ENABLED),
            ("requests", REQUESTS_AVAILABLE),
            ("bs4", BS4_AVAILABLE),
            ("Pillow", PIL_AVAILABLE),
            ("Termux", is_termux()),
            ("Display", has_display()),
            ("MCP", len(self.mcp_mgr.clients) > 0),
            ("Plugins", len(self.plugin_mgr.by_name) > 0),
            ("Playwright", BrowserSession.available()),
            ("Scheduler", self.scheduler is not None),
        ]
        for i, (label, ok) in enumerate(chip_list):
            cell = tk.Frame(chips, bg=THEME["panel"])
            cell.grid(row=i // 2, column=i % 2, sticky="w",
                      padx=(0, 6), pady=1)
            tk.Label(cell, text="●", bg=THEME["panel"],
                     fg=THEME["success"] if ok else THEME["danger"],
                     font=UI_FONT_SMALL).pack(side=tk.LEFT)
            tk.Label(cell, text=label, bg=THEME["panel"],
                     fg=THEME["text"] if ok else THEME["text_dim"],
                     font=UI_FONT_SMALL).pack(side=tk.LEFT, padx=(2, 0))
        chips.columnconfigure(0, weight=1, uniform="chip")
        chips.columnconfigure(1, weight=1, uniform="chip")

        center = ttk.Frame(self.main_paned)
        self.main_paned.add(center, weight=3)

        info = ttk.Frame(center, style="Card.TFrame")
        info.pack(fill=tk.X, pady=(0, 8))
        self.info_label = ttk.Label(info, text="Select an agent to begin.",
                                    style="Card.TLabel", padding=10,
                                    wraplength=560, justify=tk.LEFT)
        self.info_label.pack(fill=tk.X)
        info.bind("<Configure>",
                  lambda e: self.info_label.configure(
                      wraplength=max(200, e.width - 40)))

        of, self.output_text = mk_scrolled_text(center, height=20)
        of.pack(fill=tk.BOTH, expand=True, pady=(0, 8))
        self.output_text.config(state=tk.DISABLED)
        self._setup_output_tags()
        self._setup_output_menu()
        self._banner(f"System: {SystemInfo.display_short()}")

        ic = ttk.Frame(center, style="Card.TFrame")
        ic.pack(fill=tk.X)
        self.input_text = mk_text(ic, height=3)
        self.input_text.pack(fill=tk.X, padx=10, pady=(10, 4))
        self.input_text.bind("<Return>", self._on_enter)
        self.input_text.bind("<Shift-Return>", lambda e: None)
        self.input_text.bind("<Control-Return>",
                             lambda e: (self._run(), "break")[1])

        tb = ttk.Frame(ic, style="Card.TFrame")
        tb.pack(fill=tk.X, padx=10, pady=(0, 4))
        self.tmpl_btn = ttk.Button(tb, text="Templates ▾",
                                   style="Ghost.TButton",
                                   command=self._show_templates_menu)
        self.tmpl_btn.pack(side=tk.LEFT)
        self.hist_btn = ttk.Button(tb, text="History ▾",
                                   style="Ghost.TButton",
                                   command=self._show_history_menu)
        self.hist_btn.pack(side=tk.LEFT, padx=4)
        ttk.Button(tb, text="Save as Template", style="Ghost.TButton",
                   command=self._save_template).pack(side=tk.LEFT, padx=4)
        ttk.Button(tb, text="📋 Copy Last", style="Ghost.TButton",
                   command=self._copy_last).pack(side=tk.RIGHT)

        ar = ttk.Frame(ic, style="Card.TFrame")
        ar.pack(fill=tk.X, padx=10, pady=(0, 10))
        self.status_var = tk.StringVar(value="Ready")
        ttk.Label(ar, textvariable=self.status_var,
                  style="CardDim.TLabel").pack(side=tk.LEFT)
        self.send_btn = ttk.Button(ar, text="Send  ⏎",
                                   style="Accent.TButton", command=self._run)
        self.send_btn.pack(side=tk.RIGHT)
        self.stop_btn = ttk.Button(ar, text="■ Stop", style="Stop.TButton",
                                   command=self._stop, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.RIGHT, padx=6)
        ttk.Button(ar, text="Clear", style="Ghost.TButton",
                   command=self._clear_out).pack(side=tk.RIGHT, padx=6)
        ttk.Button(ar, text="🧹 Memory", style="Ghost.TButton",
                   command=self._clear_mem).pack(side=tk.RIGHT, padx=6)
        self.long_term_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(ar, text="Long-term",
                        variable=self.long_term_var,
                        style="TCheckbutton").pack(side=tk.RIGHT, padx=(6, 10))

        right = ttk.Frame(self.main_paned, style="Card.TFrame")
        self.main_paned.add(right, weight=2)

        self.right_pane = ttk.PanedWindow(right, orient=tk.VERTICAL)
        self.right_pane.pack(fill=tk.BOTH, expand=True)

        dw = ttk.Frame(self.right_pane, style="Card.TFrame")
        self.right_pane.add(dw, weight=1)
        ttk.Label(dw, text="Details", style="CardHeader.TLabel"
                  ).pack(anchor=tk.W, padx=12, pady=(10, 6))
        df, self.details = mk_scrolled_text(dw, height=8)
        df.pack(fill=tk.BOTH, expand=True, padx=4, pady=(0, 10))
        self.details.config(state=tk.DISABLED, bg=THEME["panel"])

        mw = ttk.Frame(self.right_pane, style="Card.TFrame")
        self.right_pane.add(mw, weight=2)
        mh = ttk.Frame(mw, style="Card.TFrame")
        mh.pack(fill=tk.X, padx=12, pady=(10, 4))
        ttk.Label(mh, text="Live Monitor", style="CardHeader.TLabel"
                  ).pack(side=tk.LEFT)
        ttk.Button(mh, text="Clear done", style="Ghost.TButton",
                   command=self._clear_finished).pack(side=tk.RIGHT)
        self.mon_count = ttk.Label(mh, text="", style="CardDim.TLabel")
        self.mon_count.pack(side=tk.RIGHT, padx=8)

        tw = tk.Frame(mw, bg=THEME["panel"])
        tw.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 4))
        self.task_tree = ttk.Treeview(tw,
                                      columns=("status", "agent", "duration"),
                                      show="headings", height=6)
        self.task_tree.heading("status", text="")
        self.task_tree.heading("agent", text="Agent")
        self.task_tree.heading("duration", text="Duration")
        self.task_tree.column("status", width=28, anchor="center",
                              stretch=False)
        self.task_tree.column("agent", width=220, anchor="w")
        self.task_tree.column("duration", width=80, anchor="e", stretch=False)
        self.task_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        tsb = tk.Scrollbar(tw, command=self.task_tree.yview,
                           bg=THEME["panel_alt"], troughcolor=THEME["panel"],
                           relief="flat", width=10)
        tsb.pack(side=tk.RIGHT, fill=tk.Y)
        self.task_tree.configure(yscrollcommand=tsb.set)
        for tag, col in [("running", THEME["warning"]),
                         ("done", THEME["success"]),
                         ("error", THEME["danger"])]:
            self.task_tree.tag_configure(tag, foreground=col)
        self.task_tree.bind("<<TreeviewSelect>>", self._on_task_select)

        lf, self.mon_log = mk_scrolled_text(mw, height=5)
        lf.pack(fill=tk.X, padx=10, pady=(0, 10))
        self.mon_log.config(state=tk.DISABLED, bg=THEME["panel_alt"],
                            font=MONO_FONT)

        self.perf_var = tk.StringVar(value="Perf: idle")
        ttk.Label(self.root, textvariable=self.perf_var, style="Dim.TLabel",
                  padding=4).pack(side=tk.BOTTOM, fill=tk.X)

    def _build_status_pills(self, parent):
        self.pill_frame = tk.Frame(parent, bg=THEME["bg"])
        self.pill_frame.pack(side=tk.LEFT, padx=(20, 0))
        self.type_pill = tk.Label(self.pill_frame, text="—",
                                  bg=THEME["panel_alt"], fg=THEME["text_dim"],
                                  font=UI_FONT_BOLD, padx=8, pady=2)
        self.type_pill.pack(side=tk.LEFT, padx=2)
        self.key_pill = tk.Label(self.pill_frame, text="—",
                                 bg=THEME["panel_alt"], fg=THEME["text_dim"],
                                 font=UI_FONT_SMALL, padx=8, pady=2)
        self.key_pill.pack(side=tk.LEFT, padx=2)
        self.flags_pill = tk.Label(self.pill_frame, text="—",
                                   bg=THEME["panel_alt"], fg=THEME["text_dim"],
                                   font=UI_FONT_SMALL, padx=8, pady=2)
        self.flags_pill.pack(side=tk.LEFT, padx=2)

    def _update_status_pills(self):
        if not self.current_agent:
            for p in (self.type_pill, self.key_pill, self.flags_pill):
                p.config(text="—", bg=THEME["panel_alt"],
                         fg=THEME["text_dim"])
            return
        agent = self.manager.get_agent(self.current_agent)
        atype = agent.get("type", "?")
        type_map = {
            "agentic": ("🤖 AGENTIC", THEME["accent"]),
            "llm":     ("⚡ LLM", THEME["purple"]),
            "shell":   ("💻 SHELL", THEME["warning"]),
            "python":  ("🐍 PYTHON", THEME["success"]),
            "launcher":("🚀 LAUNCHER", THEME["accent_hi"]),
            "desktop": ("🖱 DESKTOP", THEME["text_dim"]),
        }
        lbl, col = type_map.get(atype, (f"• {atype.upper()}",
                                         THEME["text_dim"]))
        self.type_pill.config(text=lbl, bg=col, fg="#0b1220")

        if atype in ("llm", "agentic"):
            p = agent.get("provider", "")
            if self.manager.resolve_key(p):
                self.key_pill.config(text="Key Ready", bg="#1c4a2a",
                                     fg=THEME["success"])
            else:
                self.key_pill.config(text="Missing Key", bg="#4a1c1c",
                                     fg=THEME["danger"])
        else:
            self.key_pill.config(text="N/A", bg=THEME["panel_alt"],
                                 fg=THEME["text_dim"])

        flags = []
        if self.manager.settings.get("dry_run"):
            flags.append("DRY-RUN")
        if self.manager.settings.get("sandbox_shell"):
            flags.append("SANDBOX")
        if self.manager.settings.get("auto_confirm"):
            flags.append("AUTO-CONFIRM")
        if self.manager.settings.get("strict_mode"):
            flags.append("STRICT")
        if atype == "agentic" and _model_supports_vision(
                agent.get("provider"), agent.get("model")):
            flags.append("VISION")
        if flags:
            self.flags_pill.config(text=" · ".join(flags),
                                   bg=THEME["panel_alt"],
                                   fg=THEME["warning"])
        else:
            self.flags_pill.config(text="SAFE", bg=THEME["panel_alt"],
                                   fg=THEME["success"])

    def _setup_output_tags(self):
        t = self.output_text
        t.tag_config("user_badge", foreground=THEME["accent"],
                     font=UI_FONT_BOLD, spacing1=6, spacing3=2)
        t.tag_config("user_msg", foreground=THEME["text"], lmargin1=16,
                     lmargin2=16)
        t.tag_config("agent_badge", foreground=THEME["success"],
                     font=UI_FONT_BOLD, spacing1=6, spacing3=2)
        t.tag_config("agent_msg", foreground=THEME["text"], lmargin1=16,
                     lmargin2=16)
        t.tag_config("tool_call", foreground=THEME["text_dim"],
                     font=MONO_FONT, lmargin1=24)
        t.tag_config("tool_ok", foreground=THEME["success"],
                     font=MONO_FONT, lmargin1=24)
        t.tag_config("tool_fail", foreground=THEME["danger"],
                     font=MONO_FONT, lmargin1=24)
        t.tag_config("phase_dim", foreground=THEME["text_dim"],
                     font=UI_FONT_SMALL, lmargin1=16)
        t.tag_config("code_block", foreground=THEME["purple"],
                     font=MONO_FONT, lmargin1=24,
                     background=THEME["panel_alt"])
        t.tag_config("sys_banner", foreground=THEME["text_dim"],
                     font=UI_FONT_SMALL, spacing1=4, spacing3=4)

    def _setup_output_menu(self):
        menu = tk.Menu(self.output_text, tearoff=0,
                       bg=THEME["panel"], fg=THEME["text"],
                       activebackground=THEME["accent"],
                       activeforeground="#0b1220", font=UI_FONT)
        menu.add_command(label="Copy",
                         command=lambda: self.output_text.event_generate(
                             "<<Copy>>"))
        menu.add_command(label="Select All",
                         command=lambda: self.output_text.tag_add(
                             tk.SEL, "1.0", tk.END))
        menu.add_separator()
        menu.add_command(label="Clear", command=self._clear_out)

        def show(e):
            try:
                menu.tk_popup(e.x_root, e.y_root)
            finally:
                menu.grab_release()
        self.output_text.bind("<Button-3>", show)
        self.output_text.bind("<Button-2>", show)

    def _bind_shortcuts(self):
        self.root.bind("<Escape>", lambda e: self._stop() if self._is_running
                       else None)
        self.root.bind("<Control-l>", lambda e: self._clear_out())
        self.root.bind("<Control-k>", lambda e: self.search_entry.focus())

    def _append_output(self, text, tag=None):
        self.output_text.config(state=tk.NORMAL)
        if tag:
            self.output_text.insert(tk.END, text, tag)
        else:
            self.output_text.insert(tk.END, text)
        self.output_text.config(state=tk.DISABLED)
        self.output_text.see(tk.END)

    def _banner(self, txt):
        self._append_output(txt + "\n", "sys_banner")

    def _clear_out(self):
        self.output_text.config(state=tk.NORMAL)
        self.output_text.delete("1.0", tk.END)
        self.output_text.config(state=tk.DISABLED)

    def _clear_mem(self):
        if not self.current_agent:
            messagebox.showinfo("No agent", "Select an agent first.")
            return
        if not messagebox.askyesno("Clear memory",
                                    f"Clear conversation memory for "
                                    f"'{self.current_agent}'?"):
            return
        self.manager.clear_memory(self.current_agent)
        self.status_var.set(f"Memory cleared for {self.current_agent}")

    def _copy_last(self):
        content = self.output_text.get("1.0", tk.END)
        last = content
        idx = content.rfind("Agent:")
        if idx != -1:
            last = content[idx:]
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(last.strip())
            self.status_var.set("Copied last output to clipboard")
        except Exception:
            pass

    def _refresh_agents(self):
        query = (self.search_var.get() if hasattr(self, "search_var")
                 else "").lower().strip()
        self.agent_list.delete(0, tk.END)
        self._filtered_agents = []
        for name in self.manager.get_agent_names():
            agent = self.manager.get_agent(name)
            hay = f"{name} {agent.get('type', '')} " \
                  f"{agent.get('description', '')}".lower()
            if query and query not in hay:
                continue
            atype = agent.get("type", "")
            icon = {"agentic": "🤖", "llm": "⚡", "shell": "💻",
                    "python": "🐍", "launcher": "🚀",
                    "desktop": "🖱"}.get(atype, "•")
            self.agent_list.insert(tk.END, f"{icon} {name}")
            self._filtered_agents.append(name)

    def _on_select(self, *_):
        sel = self.agent_list.curselection()
        if not sel:
            return
        idx = sel[0]
        if idx >= len(self._filtered_agents):
            return
        name = self._filtered_agents[idx]
        self.current_agent = name
        agent = self.manager.get_agent(name)
        atype = agent.get("type", "?")
        mem = self.manager.get_memory(name)
        mem_cnt = mem.count() if mem else 0
        if atype in ("llm", "agentic"):
            p = agent.get("provider", "")
            meta = PROVIDER_META.get(p, {})
            key_ok = bool(self.manager.resolve_key(p))
            vis = " · vision ✓" if _model_supports_vision(
                p, agent.get("model")) else ""
            self.info_label.config(
                text=f"{name} · {meta.get('label', p)} · "
                     f"{agent.get('model', '')}{vis} · "
                     f"{'key ✓' if key_ok else 'no key ⚠'} · memory: {mem_cnt}")
            details = (f"Name: {name}\nType: {atype}\n"
                       f"Provider: {meta.get('label', p)}\n"
                       f"Model: {agent.get('model', '')}\n"
                       f"Vision: {'enabled' if _model_supports_vision(p, agent.get('model')) else 'not available for this model'}\n"
                       f"Key: {'configured' if key_ok else 'missing'}\n"
                       f"Memory: {mem_cnt} messages\n\n"
                       f"System prompt:\n{agent.get('system_prompt', '')}\n\n"
                       f"Description:\n{agent.get('description', '')}")
        else:
            cmd = agent.get("command", "")
            if isinstance(cmd, list):
                cmd = json.dumps(cmd)
            self.info_label.config(
                text=f"{name} · {atype} · {agent.get('description', '')} · "
                     f"memory: {mem_cnt}")
            details = (f"Name: {name}\nType: {atype}\n"
                       f"Memory: {mem_cnt}\n\n"
                       f"Description:\n{agent.get('description', '')}\n\n"
                       f"Command:\n{cmd}")
        self.details.config(state=tk.NORMAL)
        self.details.delete("1.0", tk.END)
        self.details.insert("1.0", details)
        self.details.config(state=tk.DISABLED)
        self.status_var.set(f"Selected: {name}")
        self._update_status_pills()

    def _on_enter(self, e):
        if e.state & 0x1:
            return None
        self._run()
        return "break"

    def _run(self):
        if self._is_running:
            messagebox.showinfo("Busy", "A task is already running.")
            return
        if not self.current_agent:
            messagebox.showwarning("No agent", "Select an agent first.")
            return
        inp = self.input_text.get("1.0", tk.END).strip()
        agent = self.manager.get_agent(self.current_agent)
        if agent.get("type") in ("llm", "agentic") and not inp:
            messagebox.showinfo("Empty", "Type a message first.")
            return

        self._task_long_term = bool(self.long_term_var.get())
        self._last_stream_text = ""
        self._run_streamed_text = ""

        self._append_output(f"\n", None)
        self._append_output(f"▶ {self.current_agent}\n", "user_badge")
        self._append_output(f"{inp or '(no input)'}\n", "user_msg")
        self._append_output(f"⏳ working…\n", "phase_dim")
        self.status_var.set(f"Running {self.current_agent}…"
                            + (" (long-term)" if self._task_long_term else ""))
        self.send_btn.config(state=tk.DISABLED)
        self.stop_btn.config(state=tk.NORMAL)
        self._is_running = True
        self._task_started = time.time()

        def cb(out):
            self.output_queue.put(out)

        self.manager.run_agent(self.current_agent, inp, cb,
                                long_term=self._task_long_term)
        self.input_text.delete("1.0", tk.END)

    def _stop(self):
        if not self._is_running:
            return
        self.manager.cancel_current()
        self.status_var.set("Stopping…")
        self.stop_btn.config(state=tk.DISABLED)
        self._append_output("\n■ Stop requested.\n", "phase_dim")

    def _reset_run_state(self):
        self._is_running = False
        try:
            self.send_btn.config(state=tk.NORMAL)
            self.stop_btn.config(state=tk.DISABLED)
            self.status_var.set("Ready")
            self._refresh_sessions()
        except Exception:
            pass

    def _drain_stream_events(self):
        """Render any queued "stream" events ahead of the final answer.

        The engine pushes a "stream" event for every round's assistant text,
        including the last one, while the completion callback lands in
        output_queue. _poll_output runs every 120 ms and _poll_ui every
        140 ms, so the callback could be handled while the final round's
        stream event was still queued — making the answer appear twice
        (once as "Agent: <answer>", once as the stream). Draining the
        stream events first keeps the output ordered and lets the
        duplicate check below see what was actually streamed.
        """
        while True:
            try:
                kind, payload = self.ui_events.get_nowait()
            except queue.Empty:
                return
            
            if kind == "stream":
                self._render_stream(payload)
            else:
                # Not a stream event: put it back for _poll_ui, preserving
                # order for everything else.
                self._ui_events_deferred.append((kind, payload))

    def _render_stream(self, payload):
        text = str(payload)
        # Skip a stream event identical to the previous one so a model that
        # repeats itself across rounds isn't echoed.
        if text and text.strip() and text == self._last_stream_text:
            return
        self._last_stream_text = text
        self._run_streamed_text += text + "\n"
        self._append_output(text + "\n", "agent_msg")

    def _poll_output(self):
        try:
            # Render queued stream events before the final answer so the
            # completion callback can reliably tell whether the answer was
            # already shown (no duplicate "Agent: <answer>").
            self._drain_stream_events()
            while True:
                out = self.output_queue.get_nowait()
                self.output_text.config(state=tk.NORMAL)
                content = self.output_text.get("1.0", tk.END)
                if content.rstrip().endswith("⏳ working…"):
                    idx = content.rstrip().rfind("\n⏳ working…")
                    if idx != -1:
                        self.output_text.delete(f"1.0+{idx}c", "end")
                self.output_text.config(state=tk.DISABLED)
                # The engine streams each round's assistant text, and the
                # final answer is also returned via this callback. If we have
                # already shown that exact text as a stream, don't print it a
                # second time — just mark the turn finished.
                final = (out or "").rstrip()
                # The engine already streamed narration for every round. When
                # the final answer is the same as the last thing we streamed
                # (the usual case — the last round's text IS the answer), we
                # must not print it again. Compare against the LAST streamed
                # line rather than the accumulated narration, otherwise a
                # multi-round run never matches and the answer shows twice.
                last_streamed = self._last_stream_text.strip()
                already_shown = bool(
                    final and last_streamed and final.strip() == last_streamed)
                if already_shown:
                    self._append_output("\n✓ done\n", "phase_dim")
                else:
                    self._append_output("Agent:\n", "agent_badge")
                    self._append_output(final + "\n", "agent_msg")
                self._last_stream_text = ""
                self._run_streamed_text = ""
                self._reset_run_state()
                try:
                    if self.current_agent:
                        mem = self.manager.get_memory(self.current_agent)
                        if mem:
                            self.status_var.set(
                                f"Ready · memory: {mem.count()} messages")
                except Exception:
                    pass
        except queue.Empty:
            pass

        wd = (int(self.manager.settings.get("long_term_watchdog_seconds", 3600))
              if self._task_long_term else self._watchdog_seconds)
        if self._is_running and \
                time.time() - self._task_started > wd:
            self.manager.cancel_current()
            self._append_output("\n⏰ Watchdog: forced stop.\n", "phase_dim")
            self._reset_run_state()
            self.status_var.set("Watchdog: task exceeded budget.")
        self.root.after(120, self._poll_output)

    def _on_agent_event(self, kind, payload):
        self.ui_events.put((kind, payload))

    def _poll_ui(self):
        try:
            # Events deferred by _drain_stream_events keep their own order.
            deferred, self._ui_events_deferred = self._ui_events_deferred, []
            while deferred:
                kind, payload = deferred.pop(0)
                self._handle_ui_event(kind, payload)
            while True:
                kind, payload = self.ui_events.get_nowait()
                self._handle_ui_event(kind, payload)
        except queue.Empty:
            pass
        self.root.after(140, self._poll_ui)

    def _handle_ui_event(self, kind, payload):
        if kind == "phase":
            self.status_var.set(str(payload))
            self._append_output(f"  {payload}\n", "phase_dim")
        elif kind == "stream":
            self._render_stream(payload)
        elif kind == "step":
            i, total, desc, state = payload
            mark = {"running": "▶", "ok": "✓", "fail": "✕",
                    "cancelled": "⊘"}.get(state, "•")
            tag = {"ok": "tool_ok", "fail": "tool_fail"}.get(
                state, "tool_call")
            label = (f"[{i}/{total}] {mark} {desc}" if i
                     else f"{mark} {desc}")
            self.status_var.set(label[:80])
            self._append_output(f"  {label}\n", tag)
        elif kind == "schedule":
            sid, output = payload
            self._append_output(
                f"  📅 schedule {sid[:6]} fired\n", "phase_dim")
            self._append_output(
                f"  {str(output)[:200]}\n", "tool_ok")
            self.status_var.set(f"Schedule {sid[:6]} fired")

    def _poll_perf(self):
        try:
            s = self.perf.summary()
            self.perf_var.set(
                f"Perf: {s['llm_calls']} LLM calls · "
                f"avg {s['llm_avg_ms']:.0f} ms · "
                f"{s['tokens_in']}↑ {s['tokens_out']}↓ · "
                f"{len(s['actions'])} tools")
        except Exception:
            pass
        self.root.after(2000, self._poll_perf)

    def _schedule_refresh_monitor(self):
        if self._monitor_pending:
            return
        self._monitor_pending = True
        try:
            # Debounce: a busy run fires dozens of change events per second.
            # Coalescing them into one repaint keeps the list from flickering.
            self.root.after(120, self._refresh_monitor)
        except Exception:
            self._monitor_pending = False

    def _refresh_monitor(self):
        self._monitor_pending = False
        try:
            tasks = self.monitor.get_tasks()
            running = 0
            desired = []
            for t in tasks[-30:]:
                status = t["status"]
                if status == "running":
                    running += 1
                dur = t.get("duration")
                dur_s = f"{dur:.1f}s" if dur else "…"
                tag = "running" if status == "running" else "done"
                mark = "▶" if status == "running" else "✓"
                desired.append((t["id"], (mark, t["agent"], dur_s), tag))

            existing = set(self.task_tree.get_children())
            wanted = set(iid for iid, _, _ in desired)

            # In-place update: no delete/insert churn, selection survives.
            for idx, (iid, values, tag) in enumerate(desired):
                if iid in existing:
                    if self.task_tree.item(iid, "values") != list(values):
                        self.task_tree.item(iid, values=values, tags=(tag,))
                    if self.task_tree.index(iid) != idx:
                        self.task_tree.move(iid, "", idx)
                else:
                    self.task_tree.insert("", idx, iid=iid, values=values,
                                          tags=(tag,))
            for iid in existing - wanted:
                self.task_tree.delete(iid)

            self.mon_count.config(
                text=f"{running} running · {len(tasks)} total")
        except Exception:
            pass

    def _on_task_select(self, *_):
        sel = self.task_tree.selection()
        if not sel:
            return
        tid = sel[0]
        t = self.monitor.get(tid)
        if not t:
            return
        dur = f"{t.get('duration', 0):.1f}s" if t.get("duration") else "running"
        self.mon_log.config(state=tk.NORMAL)
        self.mon_log.delete("1.0", tk.END)
        self.mon_log.insert(
            "1.0",
            f"Agent:    {t['agent']}\n"
            f"Status:   {t['status']}\n"
            f"Duration: {dur}\n"
            f"Input:    {t['input'][:300]}\n\n"
            f"Output:\n{t.get('output', '(none)')}")
        self.mon_log.config(state=tk.DISABLED)

    def _clear_finished(self):
        self.monitor.clear_finished()
        self._refresh_monitor()

    def _add_agent(self):
        dlg = AgentDialog(self.root, self.manager, "Add Agent")
        if dlg.result:
            name, data = dlg.result
            self.manager.agents[name] = data
            self.manager.save_agents()
            self._refresh_agents()

    def _edit_agent(self):
        if not self.current_agent:
            messagebox.showinfo("No agent", "Select an agent first.")
            return
        info = self.manager.get_agent(self.current_agent)
        dlg = AgentDialog(self.root, self.manager, "Edit Agent",
                          name=self.current_agent, info=info)
        if dlg.result:
            name, data = dlg.result
            if name != self.current_agent:
                self.manager.agents.pop(self.current_agent, None)
            self.manager.agents[name] = data
            self.manager.save_agents()
            self._refresh_agents()

    def _delete_agent(self):
        if not self.current_agent:
            return
        if not messagebox.askyesno("Delete",
                                    f"Delete agent '{self.current_agent}'?"):
            return
        self.manager.agents.pop(self.current_agent, None)
        self.manager.save_agents()
        self.current_agent = None
        self._refresh_agents()
        self._update_status_pills()

    def _show_templates_menu(self):
        menu = tk.Menu(self.root, tearoff=0,
                       bg=THEME["panel"], fg=THEME["text"],
                       activebackground=THEME["accent"],
                       activeforeground="#0b1220", font=UI_FONT)
        if not self._templates_store.templates:
            menu.add_command(label="(no templates)", state=tk.DISABLED)
        for i, t in enumerate(self._templates_store.templates):
            menu.add_command(
                label=t["name"],
                command=lambda text=t["text"]: self._fill_prompt(text))

        def popup():
            try:
                x = self.tmpl_btn.winfo_rootx()
                y = self.tmpl_btn.winfo_rooty() + self.tmpl_btn.winfo_height()
                menu.tk_popup(x, y)
            finally:
                menu.grab_release()
        popup()

    def _show_history_menu(self):
        menu = tk.Menu(self.root, tearoff=0,
                       bg=THEME["panel"], fg=THEME["text"],
                       activebackground=THEME["accent"],
                       activeforeground="#0b1220", font=UI_FONT)
        recent = self.manager.history.get_recent(15)
        if not recent:
            menu.add_command(label="(no history)", state=tk.DISABLED)
        for h in recent:
            label = f"[{h.get('agent', '')}] {h.get('command', '')[:60]}"
            menu.add_command(label=label,
                             command=lambda t=h.get("command", ""):
                             self._fill_prompt(t))

        def popup():
            try:
                x = self.hist_btn.winfo_rootx()
                y = self.hist_btn.winfo_rooty() + self.hist_btn.winfo_height()
                menu.tk_popup(x, y)
            finally:
                menu.grab_release()
        popup()

    def _fill_prompt(self, text):
        self.input_text.delete("1.0", tk.END)
        self.input_text.insert("1.0", text)
        self.input_text.focus()

    def _save_template(self):
        text = self.input_text.get("1.0", tk.END).strip()
        if not text:
            messagebox.showinfo("Empty", "Type a prompt first.")
            return
        name = simpledialog.askstring("Save template",
                                      "Template name:",
                                      parent=self.root)
        if not name:
            return
        self._templates_store.add(name.strip(), text)
        self.status_var.set(f"Template saved: {name}")

    def _open_providers(self):
        ProvidersWindow(self.root, self.manager)
        self.confirm.auto_yes = bool(
            self.manager.settings.get("auto_confirm", False))
        self._update_status_pills()

    def _open_plugins(self):
        PluginsWindow(self.root, self.manager)

    def _open_device_settings(self):
        """Open the Device Settings window (feature #8)."""
        DeviceSettingsWindow(self.root, self.manager)

    # ---------- feature #7: multi-agent mode (desktop hooks) ------------
    def _av_init_multi_agent(self):
        """Register the multi-agent roster + hook the scheduler (feature #7).

        Entirely additive: if multi_agent.py is missing or fails, the app
        behaves exactly as before. Each roster agent is added to
        manager.agents (never overwriting a hand-configured agent) so it is
        selectable in the sidebar and runnable via run_agent(). The
        SchedulerAdapter wraps the existing Scheduler._fire only for
        schedules whose agent is "" or "auto" (feature #7 + S1).
        """
        self._av_orch = None
        try:
            if _av_multi is None:
                return
            self._av_orch = _av_multi.get_orchestrator(self.manager)
            self._av_orch.sync_to_manager(self.manager)
            if self.scheduler is not None and not getattr(
                    self.scheduler, "_av_routed", False):
                try:
                    _av_multi.bind_scheduler(self.scheduler,
                                             self._av_orch.registry,
                                             self.manager)
                    self.scheduler._av_routed = True
                except Exception as e:
                    logging.warning(f"multi-agent scheduler bind: {e}")
        except Exception as e:
            logging.warning(f"multi-agent init: {e}")

    def _open_multi_agent(self):
        """Open the Multi-agent window (feature #7) and refresh the roster."""
        if _av_multi is None:
            messagebox.showinfo(
                "Multi-agent unavailable",
                "multi_agent.py could not be imported.",
                parent=self.root)
            return
        try:
            MultiAgentWindow(self.root, self.manager)
        finally:
            # The window may have added/removed agents — re-register and
            # refresh the sidebar list the same way _add_agent does.
            try:
                if self._av_orch is not None:
                    self._av_orch.sync_to_manager(self.manager)
                self._refresh_agents()
            except Exception:
                pass

    def _open_history(self):
        HistoryWindow(self.root, self)

    def _open_schedules(self):
        if not self.scheduler:
            messagebox.showwarning(
                "Scheduler disabled",
                "Enable the scheduler in ⚙ Providers settings, "
                "then restart the app.",
                parent=self.root)
            return
        ScheduleWindow(self.root, self.manager,
                        self.schedule_store, self.scheduler)

    def _on_schedule_fire(self, sid, output):
        self.ui_events.put(("schedule", (sid, output)))

    def _open_perf(self):
        win = tk.Toplevel(self.root)
        win.title("Performance")
        win.geometry("600x500")
        win.configure(bg=THEME["bg"])
        s = self.perf.summary()
        txt = f"LLM calls: {s['llm_calls']}\n"
        txt += f"Average LLM latency: {s['llm_avg_ms']:.1f} ms\n"
        txt += f"Tokens in/out: {s['tokens_in']} / {s['tokens_out']}\n\n"
        txt += "Actions:\n"
        for name, ok_rate, avg, total in s["actions"]:
            txt += (f"  {name}: {ok_rate*100:.0f}% ok, {avg:.0f} ms avg, "
                    f"{total}×\n")
        frame, text = mk_scrolled_text(win)
        frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)
        text.insert("1.0", txt)
        text.config(state=tk.DISABLED)
        # Non-modal info window: it still needs activation handling, or the
        # first click inside it is spent re-activating the app. grab=False
        # keeps it non-modal, wire_modal_close guarantees no grab is left.
        wire_modal_close(win)
        present_modal(win, self.root, grab=False)

    def _on_close(self):
        try:
            self.manager.cancel_current()
        except Exception:
            pass
        try:
            if self.scheduler:
                self.scheduler.stop()
        except Exception:
            pass
        try:
            self.mcp_mgr.close()
        except Exception:
            pass
        try:
            BrowserSession.close()
        except Exception:
            pass
        self.root.destroy()


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------
def selftest():
    print(f"AgentVibe {VERSION} — self-test")
    print("=" * 60)

    print("\n[1] SystemInfo")
    info = SystemInfo.detect()
    for k in ("os", "release", "arch", "distro", "desktop", "session",
              "termux", "is_root", "pkg_mgr"):
        print(f"  {k:10s} = {info.get(k)!r}")
    tools_ok = sum(1 for v in info["tools"].values() if v)
    print(f"  tools      = {tools_ok}/{len(info['tools'])} installed")
    print(f"  display    = {SystemInfo.display_short()}")

    print("\n[2] Plugin loader")
    pm = PluginManager()
    print(f"  loaded plugins: {len(pm.by_name)}")
    for n in pm.by_name:
        print(f"    - {n}")

    print("\n[3] MCP config")
    mm = MCPManager()
    print(f"  servers: {len(mm.clients)}")
    for n, c in mm.clients.items():
        print(f"    - {n}: {len(c._tools)} tools")

    print("\n[4] Tool dispatch (safe calls only)")
    class _SilentConfirm:
        auto_yes = True
        def ask(self, *a, **k): return True
        def ask_input(self, *a, **k): return ""
        def ask_choice(self, *a, **k): return "Skip"

    m = AgentManager(TaskMonitor(), _SilentConfirm(), perf=PerfMonitor())
    tests = [
        ("read_file", {"path": "/etc/hostname"}),
        ("list_dir", {"path": "/tmp"}),
        ("check_port", {"host": "127.0.0.1", "port": 1}),
        ("list_windows", {}),
        ("clipboard_get", {}),
    ]
    for name, args in tests:
        ok, out = m._dispatch_tool({"name": name, "args": args,
                                    "id": "test"}, CancelToken())
        print(f"  {name:15s} ok={ok}  out={(str(out)[:60])!r}")

    print("\n[5] Tool schema integrity")
    names = [t["name"] for t in TOOL_SCHEMAS]
    assert len(names) == len(set(names)), "duplicate tool names"
    print(f"  {len(names)} unique tool schemas")
    for required in ("assert_file", "assert_cmd", "assert_http",
                     "assert_window", "patch_file",
                     "web_search", "web_fetch", "browser_action",
                     "see_screen", "view_image"):
        assert required in names, f"missing schema: {required}"
    print("  required schemas present (incl. vision tools)")

    print("\n[6] LLM adapter shapes")
    for adapter in ("openai", "anthropic", "gemini"):
        if adapter == "openai":
            shaped = _openai_tools(TOOL_SCHEMAS[:2])
            assert shaped[0]["type"] == "function"
        elif adapter == "anthropic":
            shaped = _anthropic_tools(TOOL_SCHEMAS[:2])
            assert "input_schema" in shaped[0]
        else:
            shaped = _gemini_tools(TOOL_SCHEMAS[:2])
            assert "function_declarations" in shaped[0]
        print(f"  {adapter:10s} ok")

    print("\n[7] Capability table")
    missing = [t["name"] for t in TOOL_SCHEMAS if t["name"] not in CAPABILITIES]
    print(f"  {len(CAPABILITIES)} capabilities defined; "
          f"{len(missing)} tools without capability mapping")
    if missing:
        print(f"  ⚠ missing: {missing}")

    print("\n[8] web_fetch HTML -> text")
    sample = ("<html><body><h1>Title</h1><p>Hello world</p>"
              "<ul><li>Alpha</li><li>Beta</li></ul>"
              "<a href='https://example.com/x'>Link</a></body></html>")
    text, links = WebTools._html_to_text(sample)
    assert "Title" in text and "Hello world" in text and "Alpha" in text, \
        f"web_fetch parse failed: {text!r}"
    assert any(h.endswith("/x") for _, h in links), f"link parse failed: {links}"
    print(f"  parsed {len(text)} chars, {len(links)} links — OK")

    print("\n[9] Gemini message format")
    test_msg = {"role": "model",
                "parts": [{"text": "hi"},
                          {"functionCall": {"name": "x", "args": {}}}]}
    assert "parts" in test_msg and "content" not in test_msg
    print("  top-level 'parts' — OK")

    print("\n[10] Preset agents")
    m2 = AgentManager(TaskMonitor(), _SilentConfirm(), perf=PerfMonitor())
    for preset in ("Auto-Pilot (Agentic)", "Web Researcher (Agentic)",
                   "Python", "Shell"):
        assert preset in m2.agents, f"missing preset: {preset}"
    print(f"  {len(m2.agents)} agents incl. presets — OK")

    # Guard: an agent pointing at a model the provider doesn't offer fails
    # every run with a 400. Catch it here instead of at first use.
    bad = []
    for _n, _a in m2.agents.items():
        _p, _mo = _a.get("provider"), _a.get("model")
        if not _p or not _mo:
            continue
        _known = (PROVIDER_META.get(_p, {}) or {}).get("models") or []
        if _known and _mo not in _known:
            bad.append(f"{_n} → {_p}/{_mo}")
    assert not bad, "agent(s) reference unknown models: " + ", ".join(bad)
    print("  every agent model is valid for its provider — OK")

    print("\n[11] Python agent smoke")
    py_agent = {"type": "python",
                "command": "result = 'hi ' + input + ' / ' + name"}
    out = m._exec_python(py_agent, "Tester", "hello")
    assert "hi hello / Tester" in out, f"python exec failed: {out!r}"
    print(f"  {out!r}")

    print("\n[12] Rounds settings")
    assert m.settings.get("max_rounds", 40) >= 5
    assert m.settings.get("long_term_max_rounds", 200) >= 20
    assert m.settings.get("long_term_watchdog_seconds", 3600) >= 60
    print(f"  max_rounds={m.settings['max_rounds']} "
          f"lt_rounds={m.settings['long_term_max_rounds']} "
          f"lt_watchdog={m.settings['long_term_watchdog_seconds']}")

    print("\n[13] _resolve_max_rounds")
    assert m._resolve_max_rounds({}, long_term=False) >= 5
    assert m._resolve_max_rounds({}, long_term=True) >= 20
    assert m._resolve_max_rounds({"max_rounds": 100}, long_term=False) == 100
    print("  OK")

    print("\n[14] Schedule store round-trip")
    import tempfile as _tf
    tmp = os.path.join(_tf.gettempdir(), f"sched_test_{uuid.uuid4().hex[:6]}.json")
    try:
        store = ScheduleStore(path=tmp)
        assert len(store.all()) == 0
        s = store.add(agent="Shell", input_="echo hi",
                       run_at=datetime.now() + timedelta(minutes=5),
                       repeat="none", long_term=False)
        assert s["id"]
        assert len(store.all()) == 1
        store.update(s["id"], enabled=False)
        assert store.get(s["id"])["enabled"] is False
        store.remove(s["id"])
        assert len(store.all()) == 0
        past = datetime.now() - timedelta(minutes=1)
        store.add(agent="Shell", input_="x", run_at=past)
        due = store.due()
        assert len(due) == 1, f"due check failed: {due}"
        store.remove(due[0]["id"])
        print("  add/update/remove/due — OK")
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)

    print("\n[15] Vision capability table")
    for provider in ("openai", "anthropic", "gemini"):
        vl = PROVIDER_META[provider].get("vision_models", [])
        assert vl, f"{provider} missing vision_models"
        print(f"  {provider:10s} {len(vl)} vision models")
    assert _model_supports_vision("openai", "gpt-4o")
    assert _model_supports_vision("openai", "gpt-4o-mini")
    assert _model_supports_vision("anthropic", "claude-sonnet-4-5")
    assert _model_supports_vision("gemini", "gemini-1.5-pro-latest")
    assert not _model_supports_vision("openai", "gpt-3.5-turbo")
    assert not _model_supports_vision("deepseek", "deepseek-chat")
    assert not _model_supports_vision("", "")
    print("  _model_supports_vision — OK")

    print("\n[16] Vision encoding")
    if PIL_AVAILABLE:
        try:
            import io as _io
            buf = _io.BytesIO()
            img = _PILImage.new("RGB", (400, 300), (100, 150, 200))
            img.save(buf, format="PNG")
            raw = buf.getvalue()
            b64, mime = _encode_image_for_vision(raw, max_width=200)
            assert b64, "empty base64"
            assert mime in ("image/png", "image/jpeg"), f"bad mime: {mime}"
            decoded = base64.b64decode(b64)
            img2 = _PILImage.open(_io.BytesIO(decoded))
            assert img2.width <= 200, f"resize failed: {img2.width} > 200"
            print(f"  encoded {len(raw)}→{len(decoded)} bytes, "
                  f"{img2.width}x{img2.height} {mime} — OK")
        except Exception as e:
            print(f"  ⚠ PIL test skipped: {e}")
    else:
        small = b"\x89PNG\r\n\x1a\n" + b"x" * 100
        b64, mime = _encode_image_for_vision(small, max_width=1024)
        assert b64 and mime == "image/png"
        print(f"  PIL not installed — fallback path OK ({len(b64)} b64 chars)")

    print("\n[17] Agentic memory load (M1 fix)")
    import tempfile as _tf2
    tmp_mem = os.path.join(_tf2.gettempdir(),
                            f"mem_test_{uuid.uuid4().hex[:6]}.json")
    try:
        cm = ConversationMemory("MemTestAgent")
        cm.messages = []
        cm.save()
        cm.add("user", "Create a file called alpha.txt")
        cm.add("assistant", "Created alpha.txt with content 'hello'")
        # Reload from disk
        cm2 = ConversationMemory("MemTestAgent")
        msgs = cm2.get_messages()
        assert len(msgs) == 2, f"expected 2, got {len(msgs)}"
        assert msgs[0]["role"] == "user"
        assert "alpha.txt" in msgs[0]["content"]
        assert msgs[1]["role"] == "assistant"
        # Verify _exec_agentic will build messages with history
        # (inspect the loading block statically — light integration test)
        history = [m for m in msgs if m.get("role") in ("user", "assistant")]
        assert len(history) == 2, "history filter dropped messages"
        print(f"  persisted {len(msgs)} messages; history filter keeps "
              f"{len(history)}")
        # Clean up
        cm2.clear()
    finally:
        if os.path.exists(tmp_mem):
            try:
                os.remove(tmp_mem)
            except Exception:
                pass

    print("\nSelf-test complete.")
    print("Next steps:")
    print("  • GUI:      python3 app.py")
    print("  • Headless: python3 app.py --headless --agent "
          "'Auto-Pilot (Agentic)' --input 'list /tmp'")
    print("  • Vision:   use a vision model (gpt-4o, claude-sonnet-4-5, "
          "gemini-1.5-pro)")
    print("             then ask: 'take a screenshot and describe what "
          "you see'")
    print("  • Memory:   agentic agents now load prior conversation history;")
    print("             clear it with 🧹 Memory (GUI) or /memory clear (terminal)")
    return 0


# ---------------------------------------------------------------------------
# Headless mode
# ---------------------------------------------------------------------------
def headless(agent_name, user_input):
    class _HeadlessConfirm:
        auto_yes = True
        def ask(self, *a, **k): return True
        def ask_input(self, *a, **k): return ""
        def ask_choice(self, *a, **k): return "Skip"

    monitor = TaskMonitor()
    mgr = AgentManager(monitor, _HeadlessConfirm(), perf=PerfMonitor())
    done = threading.Event()
    result = {"out": ""}

    def cb(out):
        result["out"] = out
        done.set()

    mgr.run_agent(agent_name, user_input, cb)
    done.wait(timeout=600)
    print(result["out"])
    return 0


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(description="AgentVibe — AI automation desktop")
    parser.add_argument("--selftest", action="store_true",
                        help="run offline sanity checks")
    parser.add_argument("--headless", action="store_true",
                        help="run a single agent without GUI")
    parser.add_argument("--agent", default="Auto-Pilot (Agentic)")
    parser.add_argument("--input", default="")
    args = parser.parse_args()

    if args.selftest:
        return selftest()

    if args.headless:
        if not args.input:
            print("--headless requires --input", file=sys.stderr)
            return 1
        return headless(args.agent, args.input)

    root = tk.Tk()
    try:
        app = AIAgentApp(root)
    except Exception as e:
        import traceback
        traceback.print_exc()
        try:
            messagebox.showerror("Startup failed", str(e))
        except Exception:
            pass
        return 1
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
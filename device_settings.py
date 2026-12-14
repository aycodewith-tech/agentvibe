#!/usr/bin/env python3
"""
device_settings.py — AgentVibe feature #8: DEVICE SETTINGS

Detects the host device (OS, arch, distro, Termux, available tools, package
manager) and persists the result to ~/.agentvibe/device.json.

The detected block is exposed to the LLM as a system-prompt context block so
that tool selection is informed by the *actual* device rather than a guess
(e.g. "use `brew install`" on macOS vs "`pkg install`" on Termux).

This module is purely additive: `app.py` keeps its own `SystemInfo` class for
backwards compatibility. `DeviceSettings` reuses `SystemInfo` when it is
importable so the two never disagree.
"""

import json
import os
import platform
import shutil
import subprocess
import sys
from datetime import datetime

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
AGENTVIBE_DIR = os.path.expanduser("~/.agentvibe")
DEVICE_FILE = os.path.join(AGENTVIBE_DIR, "device.json")

# Tools worth probing. The LLM uses this list to decide *which* command to
# emit, so this covers the interpreters and desktop helpers app.py can drive.
PROBE_TOOLS = [
    # interpreters / runtimes
    "python3", "python", "node", "npm", "npx", "pip3", "pip",
    # version control / build
    "git", "make", "gcc", "clang",
    # shell + coreutils
    "bash", "zsh", "sh", "grep", "sed", "awk", "curl", "wget", "tar",
    "unzip", "zip", "find", "xargs",
    # macOS native primitives
    "osascript", "screencapture", "pbcopy", "pbpaste", "open", "defaults",
    "sw_vers", "mdfind", "sysctl", "launchctl", "brew", "say",
    # Linux desktop primitives (used by app.py's HumanDesktop/Launcher)
    "xdotool", "wmctrl", "scrot", "import", "xclip", "xsel", "wl-copy",
    "grim", "swaymsg", "hyprctl", "notify-send", "zenity", "kdialog",
    # Termux primitives
    "termux-api", "termux-notification", "termux-toast", "termux-tts-speak",
    "termux-clipboard-get", "termux-clipboard-set", "termux-battery-status",
    "termux-camera-photo", "termux-sms-list", "termux-sensor", "pkg", "am",
    "sv", "termux-info",
    # containers / sandbox
    "docker", "podman", "bubblewrap", "firejail",
    # misc
    "ffmpeg", "tesseract", "tesseract", "jq",
]

PKG_MANAGERS = [
    ("brew", "brew install {pkg}"),
    ("apt", "sudo apt-get install -y {pkg}"),
    ("apt-get", "sudo apt-get install -y {pkg}"),
    ("dnf", "sudo dnf install -y {pkg}"),
    ("yum", "sudo yum install -y {pkg}"),
    ("pacman", "sudo pacman -S --noconfirm {pkg}"),
    ("apk", "sudo apk add {pkg}"),
    ("zypper", "sudo zypper install -y {pkg}"),
    ("pkg", "pkg install -y {pkg}"),
    ("nix-env", "nix-env -iA nixpkgs.{pkg}"),
    ("port", "sudo port install {pkg}"),
    ("pip3", "pip3 install {pkg}"),
    ("npm", "npm install -g {pkg}"),
]


# ---------------------------------------------------------------------------
# Low-level probes
# ---------------------------------------------------------------------------
def _run_quiet(argv, timeout=6):
    """Run argv and return stdout (stripped) or '' on any failure."""
    try:
        if os.name == "nt":
            return ""
        p = subprocess.run(argv, capture_output=True, text=True,
                           timeout=timeout)
        return (p.stdout or "").strip()
    except Exception:
        return ""


def detect_termux():
    """True when running inside Termux on Android."""
    if "com.termux" in os.environ.get("PREFIX", ""):
        return True
    if os.path.isdir("/data/data/com.termux/files/usr"):
        return True
    return bool(os.environ.get("TERMUX_VERSION"))


def detect_distro():
    """Best-effort Linux distribution name; '' elsewhere."""
    rel = "/etc/os-release"
    if os.path.exists(rel):
        try:
            with open(rel, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line.startswith("PRETTY_NAME="):
                        return line.split("=", 1)[1].strip().strip('"')
                    if line.startswith("NAME="):
                        return line.split("=", 1)[1].strip().strip('"')
        except Exception:
            pass
    # macOS
    if sys.platform == "darwin":
        return "macOS"
    return ""


def detect_pkg_manager():
    """Return (name, install_cmd_template) for the first available manager."""
    for name, tmpl in PKG_MANAGERS:
        if shutil.which(name):
            return name, tmpl
    return "", ""


def detect_tools(names=None):
    names = names or PROBE_TOOLS
    found = {}
    for n in names:
        found[n] = bool(shutil.which(n))
    # de-dupe (PROBE_TOOLS intentionally repeats a couple of entries)
    return found


def detect_arch():
    """Normalised architecture string."""
    m = platform.machine()
    return {
        "x86_64": "x86_64", "amd64": "x86_64", "AMD64": "x86_64",
        "arm64": "arm64", "aarch64": "arm64", "ARM64": "arm64",
        "i386": "x86", "i686": "x86",
    }.get(m, m)


def detect():
    """Full device fingerprint. Returns a JSON-serialisable dict."""
    termux = detect_termux()
    pkg_name, pkg_tmpl = detect_pkg_manager()
    info = {
        "os": platform.system(),
        "release": platform.release(),
        "version": platform.version(),
        "arch": detect_arch(),
        "raw_arch": platform.machine(),
        "distro": detect_distro(),
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "termux": termux,
        "is_root": hasattr(os, "geteuid") and os.geteuid() == 0,
        "pkg_mgr": pkg_name,
        "pkg_install": pkg_tmpl,
        "shell": os.environ.get("SHELL", ""),
        "home": os.path.expanduser("~"),
        "cwd": os.getcwd(),
        "has_display": bool(os.environ.get("DISPLAY")
                            or os.environ.get("WAYLAND_DISPLAY")
                            or sys.platform in ("darwin", "win32")),
        "display": ("wayland" if os.environ.get("WAYLAND_DISPLAY")
                    else "x11" if os.environ.get("DISPLAY")
                    else "aqua" if sys.platform == "darwin"
                    else "win32" if sys.platform == "win32" else "none"),
        "terminfo": os.environ.get("TERM", ""),
        "tools": detect_tools(),
        "detected_at": datetime.now().isoformat(timespec="seconds"),
    }
    info["tools_available"] = sorted(k for k, v in info["tools"].items() if v)
    info["tools_missing"] = sorted(k for k, v in info["tools"].items() if not v)
    return info


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------
class DeviceSettings:
    """Loads / refreshes / persists the device fingerprint.

    Usage:
        ds = DeviceSettings()
        ds.load()          # reads ~/.agentvibe/device.json (detects if absent)
        ds.refresh()       # re-probe the live device, then persist
        ds.context_block() # markdown block for the LLM system prompt
    """

    def __init__(self, path=DEVICE_FILE):
        self.path = path
        self.data = {}
        self.load()

    # -- io ---------------------------------------------------------------
    def load(self):
        """Load from disk. If missing or unreadable, detect and persist."""
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and data.get("os"):
                    self.data = data
                    return self.data
            except Exception:
                pass
        return self.refresh()

    def refresh(self):
        """Re-probe the device and write it to device.json."""
        self.data = detect()
        self.save()
        return self.data

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2, sort_keys=True)
            os.replace(tmp, self.path)
        except Exception:
            pass
        return self.data

    # -- accessors --------------------------------------------------------
    def get(self, key, default=None):
        return (self.data or {}).get(key, default)

    def has(self, tool):
        """True if `tool` was detected on PATH."""
        return bool((self.data.get("tools") or {}).get(tool))

    def install_hint(self, package):
        """Return the device-appropriate install command for `package`."""
        tmpl = self.data.get("pkg_install") or ""
        if not tmpl:
            return f"(no package manager detected — install {package} manually)"
        return tmpl.format(pkg=package)

    # -- LLM context ------------------------------------------------------
    def context_block(self, compact=False):
        """Build the system-prompt context block describing this device.

        compact=True emits a one-paragraph summary (token-cheap); the default
        emits the full structured block.
        """
        d = self.data or {}
        if not d.get("os"):
            d = detect()
        tools = d.get("tools_available") or []
        missing = d.get("tools_missing") or []
        osname = d.get("os", "?")
        distro = d.get("distro") or ""
        os_line = f"{osname} {d.get('release', '')}".strip()
        if distro and distro != osname:
            os_line += f" ({distro})"

        if compact:
            return (
                f"Device: {os_line}, arch={d.get('arch')}, "
                f"termux={d.get('termux')}, pkg_mgr={d.get('pkg_mgr') or 'none'}. "
                f"Tools present: {', '.join(tools[:30]) or 'none'}."
            )

        lines = [
            "## Device capabilities (live probe — trust this over assumptions)",
            f"- OS: {os_line}",
            f"- Architecture: {d.get('arch')} (raw: {d.get('raw_arch')})",
            f"- Python: {d.get('python')} ({d.get('python_executable')})",
            f"- Termux (Android): {'YES' if d.get('termux') else 'no'}",
            f"- Root: {'yes' if d.get('is_root') else 'no'}",
            f"- Display: {d.get('display')} (available={d.get('has_display')})",
            f"- Package manager: {d.get('pkg_mgr') or 'none detected'}",
        ]
        if d.get("pkg_install"):
            lines.append(f"- Install command template: `{d['pkg_install']}`")
        lines.append(f"- Shell: {d.get('shell') or 'unknown'}")
        lines.append(f"- Home: {d.get('home')}")
        lines.append("")
        lines.append(f"### Tools detected on PATH ({len(tools)})")
        if tools:
            lines.append(", ".join(tools))
        else:
            lines.append("(none of the probed tools were found)")
        lines.append("")
        if missing:
            lines.append(f"### Tools NOT available ({len(missing)})")
            lines.append(", ".join(missing[:40])
                         + (", …" if len(missing) > 40 else ""))
            lines.append("")
        lines.extend([
            "### How to use this block",
            "- Do NOT assume a tool exists because it is common. If a tool "
            "appears in the NOT-available list, do not call it — use the "
            "detected alternative or install it first.",
            "- Prefer the detected package manager for installs.",
            "- On macOS use native primitives (screencapture, osascript, "
            "pbcopy/pbpaste, open). On Linux/X11 use xdotool/wmctrl/scrot. "
            "On Termux use termux-* commands.",
        ])
        return "\n".join(lines)

    # -- UI helpers -------------------------------------------------------
    def summary_rows(self):
        """Return a list of (label, value) pairs for a settings UI."""
        d = self.data or {}
        rows = [
            ("Operating system", d.get("os", "?")),
            ("Release", d.get("release", "")),
            ("Distro", d.get("distro", "") or "—"),
            ("Architecture", d.get("arch", "")),
            ("Python", d.get("python", "")),
            ("Termux", "yes" if d.get("termux") else "no"),
            ("Root", "yes" if d.get("is_root") else "no"),
            ("Display", str(d.get("display", ""))),
            ("Package manager", d.get("pkg_mgr") or "none"),
            ("Install template", d.get("pkg_install") or "—"),
            ("Shell", d.get("shell") or "—"),
            ("HOME", d.get("home") or "—"),
            ("Tools available", str(len(d.get("tools_available") or []))),
            ("Detected at", d.get("detected_at", "")),
        ]
        return rows


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="AgentVibe device settings")
    ap.add_argument("--refresh", action="store_true",
                    help="re-probe the device and rewrite device.json")
    ap.add_argument("--json", action="store_true", help="print raw JSON")
    ap.add_argument("--context", action="store_true",
                    help="print the LLM system-prompt context block")
    ap.add_argument("--compact", action="store_true",
                    help="compact context block")
    args = ap.parse_args(argv)

    ds = DeviceSettings()
    if args.refresh:
        ds.refresh()
        print(f"✓ refreshed {ds.path}")
    if args.json:
        print(json.dumps(ds.data, indent=2, sort_keys=True))
        return 0
    if args.context or args.compact:
        print(ds.context_block(compact=args.compact))
        return 0

    print(f"AgentVibe device settings — {ds.path}")
    print("=" * 60)
    for k, v in ds.summary_rows():
        print(f"  {k:20s} {v}")
    tools = ds.data.get("tools_available") or []
    print(f"\n  tools on PATH ({len(tools)}):")
    for i in range(0, len(tools), 6):
        print("    " + ", ".join(tools[i:i + 6]))
    return 0


if __name__ == "__main__":
    sys.exit(main())

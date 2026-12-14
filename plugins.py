#!/usr/bin/env python3
"""
plugins.py — AgentVibe feature #2: PLUGIN / MCP SYSTEM

A `PluginManager` that discovers `.py` plugins in

    ~/.agentvibe/plugins/     (plain plugins)
    ~/.agentvibe/mcp/         (MCP-style tool servers, same .py contract)

Each plugin has a *mode*:

    "auto"    the agent may call the tool without asking
    "manual"  the agent MUST ask the user "Use plugin X?" before calling

The mode toggles persist to ~/.agentvibe/plugin_modes.json.

Contract compatibility: this manager understands the SAME plugin shapes that
app.py's own PluginManager accepts —

    * Plugin subclasses (app.Plugin)          — name/description/schema/run()
    * duck-typed classes with run()/execute()
    * a module-level register() -> [tools]
    * a module-level TOOLS = [dict, ...]
    * a class exposing a .tools list of method-backed tools

so existing plugins keep working unchanged. It is additive: app.py's
PluginManager is left intact and this module can be used alongside it.

CLI:
    python3 plugins.py list
    python3 plugins.py enable  <name>
    python3 plugins.py disable <name>
    python3 plugins.py create  <name>
    python3 plugins.py install <path-or-url>
    python3 plugins.py modes
"""

import importlib.util
import inspect
import json
import os
import re
import shutil
import sys
import urllib.request
from datetime import datetime

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
AGENTVIBE_DIR = os.path.expanduser("~/.agentvibe")
PLUGIN_DIR = os.path.join(AGENTVIBE_DIR, "plugins")
MCP_DIR = os.path.join(AGENTVIBE_DIR, "mcp")
MODES_FILE = os.path.join(AGENTVIBE_DIR, "plugin_modes.json")

MODE_AUTO = "auto"
MODE_MANUAL = "manual"
VALID_MODES = (MODE_AUTO, MODE_MANUAL)


def ensure_dirs():
    for d in (AGENTVIBE_DIR, PLUGIN_DIR, MCP_DIR):
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            pass


def _sanitize(name):
    """Tool-safe name (mirrors app._sanitize_tool_name closely enough)."""
    s = re.sub(r"[^a-zA-Z0-9_]", "_", str(name or "").strip())
    s = re.sub(r"_+", "_", s).strip("_")
    if s and s[0].isdigit():
        s = "t_" + s
    return s or "plugin"


def _safe_filename(p):
    return re.sub(r"[^a-zA-Z0-9_.-]", "_", os.path.basename(p))


# ---------------------------------------------------------------------------
# Adapters (same shape as app.py's _ToolAdapter)
# ---------------------------------------------------------------------------
class _Adapter:
    """Normalises a plugin-ish object to .name/.description/.schema/.run()."""

    def __init__(self, obj, meta=None):
        self._obj = obj
        self._meta = meta or {}
        self.name = (self._meta.get("name") or getattr(obj, "name", "")
                     or type(obj).__name__)
        self.description = (self._meta.get("description")
                            or getattr(obj, "description", "") or "")
        self.schema = (self._meta.get("schema")
                       or self._meta.get("parameters")
                       or getattr(obj, "schema", None)
                       or {"type": "object", "properties": {}, "required": []})
        # capability hint: unknown plugins must never inherit "read"
        self.capabilities = (self._meta.get("capabilities")
                             or getattr(obj, "capabilities", "write"))

    def run(self, args):
        fn = getattr(self._obj, "run", None)
        if callable(fn):
            return fn(args or {})
        fn = getattr(self._obj, "execute", None)
        if callable(fn):
            return fn(args or {})
        if callable(self._obj):
            return self._obj(args or {})
        return False, f"plugin '{self.name}' has no run() method"


class _DictTool:
    def __init__(self, meta):
        self._m = meta

    def run(self, args):
        fn = self._m.get("run") or self._m.get("func")
        if callable(fn):
            return fn(args or {})
        return False, "no run function in dict tool definition"


class _MethodTool:
    def __init__(self, inst, method):
        self._inst = inst
        self._m = method

    def run(self, args):
        fn = getattr(self._inst, self._m, None)
        if callable(fn):
            return fn(args or {})
        return False, f"method '{self._m}' not found"


# ---------------------------------------------------------------------------
# Mode persistence
# ---------------------------------------------------------------------------
def load_modes():
    """Read ~/.agentvibe/plugin_modes.json -> {name: 'auto'|'manual'}."""
    ensure_dirs()
    if os.path.exists(MODES_FILE):
        try:
            with open(MODES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return {k: v for k, v in data.items() if v in VALID_MODES}
        except Exception:
            pass
    return {}


def save_modes(modes):
    ensure_dirs()
    try:
        tmp = MODES_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(modes, f, indent=2, sort_keys=True)
        os.replace(tmp, MODES_FILE)
    except Exception:
        pass
    return modes


# ---------------------------------------------------------------------------
# PluginManager
# ---------------------------------------------------------------------------
class PluginManager:
    """Discovers plugins + MCP tools and tracks their auto/manual mode."""

    def __init__(self, dirs=None):
        ensure_dirs()
        self.dirs = dirs or [PLUGIN_DIR, MCP_DIR]
        self.by_name = {}        # sanitized tool name -> adapter
        self.origin = {}         # sanitized name -> source file path
        self.kind = {}           # sanitized name -> "plugin" | "mcp"
        self.errors = []
        self.modes = load_modes()
        self.load_all()

    # -- discovery --------------------------------------------------------
    def load_all(self):
        self.by_name, self.origin, self.kind, self.errors = {}, {}, {}, []
        for d in self.dirs:
            if not os.path.isdir(d):
                self.errors.append(f"missing dir: {d}")
                continue
            is_mcp = os.path.abspath(d) == os.path.abspath(MCP_DIR)
            for f in sorted(os.listdir(d)):
                if not f.endswith(".py") or f.startswith("_"):
                    continue
                p = os.path.join(d, f)
                try:
                    self._load(p, "mcp" if is_mcp else "plugin")
                except Exception as e:
                    self.errors.append(f"{f}: {type(e).__name__}: {e}")
        # prune modes for plugins that no longer exist
        return self.by_name

    def _register(self, name, adapter, path, kind):
        if not name:
            return
        sanitized = _sanitize(name)
        base, i = sanitized, 1
        while sanitized in self.by_name:
            sanitized = f"{base}_{i}"
            i += 1
        self.by_name[sanitized] = adapter
        self.origin[sanitized] = path
        self.kind[sanitized] = kind

    def _load(self, path, kind):
        modname = f"agentvibe_plugin_{_safe_filename(path)}"
        spec = importlib.util.spec_from_file_location(modname, path)
        if spec is None or spec.loader is None:
            raise ImportError("cannot create module spec")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[modname] = mod
        spec.loader.exec_module(mod)

        got_any = False

        # Style 1: module-level register() -> list of tools
        reg = getattr(mod, "register", None)
        if callable(reg):
            try:
                for it in (reg() or []):
                    if isinstance(it, dict):
                        self._register(it.get("name", ""),
                                       _Adapter(_DictTool(it), it), path, kind)
                    else:
                        self._register(getattr(it, "name", ""),
                                       _Adapter(it), path, kind)
                    got_any = True
            except Exception as e:
                self.errors.append(f"{os.path.basename(path)} register(): {e}")

        # Style 2: module-level TOOLS list
        tools = getattr(mod, "TOOLS", None)
        if isinstance(tools, (list, tuple)):
            for t in tools:
                if isinstance(t, dict) and t.get("name"):
                    self._register(t["name"], _Adapter(_DictTool(t), t),
                                   path, kind)
                    got_any = True

        # Style 3: classes (Plugin subclasses OR duck-typed)
        for _, obj in inspect.getmembers(mod, inspect.isclass):
            if obj.__module__ != mod.__name__:
                continue
            has_run = (callable(getattr(obj, "run", None))
                       or callable(getattr(obj, "execute", None)))
            if not has_run:
                continue
            try:
                inst = obj()
            except Exception as e:
                self.errors.append(f"{os.path.basename(path)}: "
                                   f"cannot instantiate {obj.__name__}: {e}")
                continue
            tl = getattr(inst, "tools", None)
            if isinstance(tl, (list, tuple)) and tl:
                for meta in tl:
                    if not isinstance(meta, dict):
                        continue
                    tname = meta.get("name", "")
                    if not tname:
                        continue
                    self._register(
                        tname,
                        _Adapter(_MethodTool(inst, meta.get("_method", tname)),
                                 {"name": tname,
                                  "description": meta.get("description", ""),
                                  "schema": meta.get("schema")
                                  or meta.get("parameters")
                                  or getattr(inst, "schema", None)}),
                        path, kind)
                    got_any = True
            else:
                nm = getattr(inst, "name", "") or obj.__name__
                self._register(nm, _Adapter(inst), path, kind)
                got_any = True

        if not got_any:
            raise ValueError("no plugins found (need Plugin subclass, "
                             "register(), TOOLS list, or class with run())")
        return got_any

    # -- modes ------------------------------------------------------------
    def mode(self, name):
        """Mode for a tool: defaults to 'manual' for safety (unknowns ask)."""
        return self.modes.get(name, MODE_MANUAL)

    def set_mode(self, name, mode):
        if mode not in VALID_MODES:
            return False
        self.modes[name] = mode
        save_modes(self.modes)
        return True

    def enable(self, name):
        """Set a plugin to AUTO (agent may call without asking)."""
        return self.set_mode(name, MODE_AUTO)

    def disable(self, name):
        """Set a plugin to MANUAL (agent must ask 'Use plugin X?')."""
        return self.set_mode(name, MODE_MANUAL)

    def toggle(self, name):
        new = MODE_MANUAL if self.mode(name) == MODE_AUTO else MODE_AUTO
        self.set_mode(name, new)
        return new

    def is_auto(self, name):
        return self.mode(name) == MODE_AUTO

    def needs_confirmation(self, name):
        """True when the agent must ask before calling this plugin."""
        return self.mode(name) != MODE_AUTO

    # -- calling ----------------------------------------------------------
    def tool_schemas(self, only_auto=False):
        out = []
        for nm, ad in self.by_name.items():
            if only_auto and not self.is_auto(nm):
                continue
            out.append({"name": nm, "description": ad.description,
                        "parameters": ad.schema})
        return out

    def call(self, name, args):
        ad = self.by_name.get(name)
        if not ad:
            return False, f"plugin '{name}' not registered"
        try:
            res = ad.run(args or {})
            if isinstance(res, tuple) and len(res) == 2:
                return res
            return True, res
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"

    # -- listing ----------------------------------------------------------
    def list_plugins(self):
        """List dicts describing every discovered plugin."""
        out = []
        for nm in sorted(self.by_name):
            out.append({
                "name": nm,
                "mode": self.mode(nm),
                "kind": self.kind.get(nm, "plugin"),
                "source": self.origin.get(nm, ""),
                "description": getattr(self.by_name[nm], "description", ""),
            })
        return out

    def summary(self):
        items = self.list_plugins()
        return {
            "total": len(items),
            "auto": sum(1 for i in items if i["mode"] == MODE_AUTO),
            "manual": sum(1 for i in items if i["mode"] == MODE_MANUAL),
            "plugins": items,
            "errors": list(self.errors),
            "dirs": list(self.dirs),
        }

    # -- create / install -------------------------------------------------
    def create(self, name, kind="plugin", force=False):
        """Scaffold a new plugin .py file. Returns its path."""
        ensure_dirs()
        sane = _sanitize(name)
        d = MCP_DIR if kind == "mcp" else PLUGIN_DIR
        path = os.path.join(d, f"{sane}.py")
        if os.path.exists(path) and not force:
            return path
        tpl = SCAFFOLD_TEMPLATE.format(name=sane)
        with open(path, "w", encoding="utf-8") as f:
            f.write(tpl)
        return path

    def install(self, src, kind="plugin"):
        """Install a plugin from a local .py path or an http(s) URL."""
        ensure_dirs()
        d = MCP_DIR if kind == "mcp" else PLUGIN_DIR
        if src.startswith(("http://", "https://")):
            fname = os.path.basename(src.split("?")[0]) or "plugin.py"
            dest = os.path.join(d, _safe_filename(fname))
            with urllib.request.urlopen(src, timeout=30) as r:
                data = r.read()
            with open(dest, "wb") as f:
                f.write(data)
        else:
            if not os.path.exists(src):
                raise FileNotFoundError(src)
            dest = os.path.join(d, _safe_filename(src))
            shutil.copyfile(src, dest)
        self.load_all()
        return dest


SCAFFOLD_TEMPLATE = '''"""
{name}.py — AgentVibe plugin (generated scaffold)

Implement run(args) and return (ok: bool, result).

Once saved, the plugin is discovered automatically. Its default mode is
"manual", meaning the agent will ask "Use plugin {name}?" before calling it.
Use `python3 plugins.py enable {name}` to switch it to auto mode.
"""


class Plugin:
    name = "{name}"
    description = "Describe what {name} does."
    schema = {{
        "type": "object",
        "properties": {{
            "text": {{"type": "string", "description": "example input"}},
        }},
        "required": [],
    }}
    capabilities = "read"

    def run(self, args):
        text = (args or {{}}).get("text", "")
        return True, f"{name} received: {{text!r}}"
'''


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="plugins.py",
                                 description="AgentVibe plugin manager")
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("list", help="list discovered plugins")
    sub.add_parser("modes", help="show plugin mode assignments")

    for c in ("enable", "disable", "toggle"):
        p = sub.add_parser(c, help=f"{c} a plugin")
        p.add_argument("name")

    p = sub.add_parser("create", help="scaffold a new plugin")
    p.add_argument("name")
    p.add_argument("--kind", choices=("plugin", "mcp"), default="plugin")
    p.add_argument("--force", action="store_true")

    p = sub.add_parser("install", help="install a plugin from path or URL")
    p.add_argument("source")
    p.add_argument("--kind", choices=("plugin", "mcp"), default="plugin")

    p = sub.add_parser("call", help="call a plugin tool")
    p.add_argument("name")
    p.add_argument("--args", default="{}", help="JSON object of arguments")

    args = ap.parse_args(argv)
    pm = PluginManager()

    if args.cmd == "list":
        s = pm.summary()
        print(f"AgentVibe plugins — {s['total']} tools "
              f"(auto={s['auto']}, manual={s['manual']})")
        print("=" * 60)
        for it in s["plugins"]:
            mark = "AUTO" if it["mode"] == MODE_AUTO else "manual"
            print(f"  [{mark:6s}] {it['name']:26s} {it['kind']:6s} "
                  f"{os.path.basename(it['source'])}")
            if it["description"]:
                print(f"            {it['description'][:70]}")
        if s["errors"]:
            print("\nerrors:")
            for e in s["errors"]:
                print(f"  ! {e}")
        return 0

    if args.cmd == "modes":
        print(json.dumps(load_modes(), indent=2, sort_keys=True))
        print(f"\nfile: {MODES_FILE}")
        return 0

    if args.cmd in ("enable", "disable", "toggle"):
        if args.name not in pm.by_name:
            print(f"✕ unknown plugin: {args.name}")
            print(f"  known: {', '.join(sorted(pm.by_name)) or '(none)'}")
            return 1
        if args.cmd == "enable":
            pm.enable(args.name)
            print(f"✓ {args.name} -> auto")
        elif args.cmd == "disable":
            pm.disable(args.name)
            print(f"✓ {args.name} -> manual")
        else:
            print(f"✓ {args.name} -> {pm.toggle(args.name)}")
        return 0

    if args.cmd == "create":
        p = pm.create(args.name, kind=args.kind, force=args.force)
        print(f"✓ scaffolded {p}")
        return 0

    if args.cmd == "install":
        try:
            p = pm.install(args.source, kind=args.kind)
            print(f"✓ installed {p}")
            return 0
        except Exception as e:
            print(f"✕ install failed: {type(e).__name__}: {e}")
            return 1

    if args.cmd == "call":
        try:
            a = json.loads(args.args)
        except Exception as e:
            print(f"✕ bad --args JSON: {e}")
            return 1
        ok, res = pm.call(args.name, a)
        print(f"{'✓' if ok else '✕'} {args.name}: {res}")
        return 0 if ok else 1

    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())

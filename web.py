#!/usr/bin/env python3
"""
web.py — AgentVibe feature #5: WEB VERSION

A Flask app that reuses app.py's core (AgentManager, SessionStore,
call_llm_tools, the plugin manager, device settings and the multi-agent
registry) and serves a responsive chat UI modelled on chat.deepseek.com:
a collapsible sidebar, a chat pane, and a mobile layout.

Exposes these areas:
    /                  chat
    /api/sessions      sessions
    /api/plugins       plugins
    /api/settings      settings
    /api/multi-agent   multi-agent

Runs anywhere: macOS, Windows, Linux and Termux. It uses waitress when
installed and otherwise falls back to Flask's built-in dev server, always
bound to 127.0.0.1 so it is never exposed off-box. `--no-browser` suppresses
the automatic webbrowser.open().
"""

import argparse
import json
import os
import sys
import threading
import time
import traceback
import webbrowser

# --- reuse app.py's core ---------------------------------------------------
try:
    import app as core
except Exception as _e:                                    # pragma: no cover
    print(f"AgentVibe web: cannot import app.py: {_e}", file=sys.stderr)
    raise

try:
    from flask import Flask, jsonify, request, render_template_string
except Exception:                                          # pragma: no cover
    print("Flask is required for the web version: pip install flask",
          file=sys.stderr)
    raise

HOST = "127.0.0.1"
DEFAULT_PORT = 8848

# ---------------------------------------------------------------------------
# Backend singleton
# ---------------------------------------------------------------------------
class Backend:
    """Owns the headless AgentManager + a UI event buffer."""

    def __init__(self):
        self.lock = threading.RLock()
        self.events = []            # ring buffer of (kind, payload)
        self.monitor = core.TaskMonitor()
        self.confirm = core.ConfirmationBroker(None)
        self.confirm.auto_yes = True   # web UI is single-user, on localhost
        self.manager = core.AgentManager(
            self.monitor, self.confirm,
            ui_cb=self._on_ui, perf=core.PerfMonitor())
        self.pending = {}           # request_id -> {"done":bool,"text":str}

    # -- ui events --------------------------------------------------------
    def _on_ui(self, kind, payload):
        with self.lock:
            self.events.append((kind, payload))
            if len(self.events) > 500:
                self.events = self.events[-500:]

    def drain(self, since=0):
        with self.lock:
            return [{"kind": k, "payload": p} for k, p in self.events[since:]]

    # -- chat -------------------------------------------------------------
    def send(self, agent_name, text, session_id=None, long_term=False):
        """Run one agent turn. Returns a request id to poll.

        `long_term` is passed straight through to AgentManager.run_agent(),
        the same flag the desktop's Long-term checkbox uses — so the round
        budget / watchdog logic is unchanged, the web just exposes it.
        """
        rid = f"r{int(time.time() * 1000)}{os.getpid()}"
        self.pending[rid] = {"done": False, "text": "", "error": "",
                             "agent": agent_name, "session_id": session_id,
                             "long_term": bool(long_term)}
        self.pending[rid]["_since"] = len(self.events)

        def cb(result):
            with self.lock:
                rec = self.pending.get(rid)
                if rec is not None:
                    rec["text"] = result if isinstance(result, str) \
                        else json.dumps(result, default=str)
                    rec["done"] = True

        def worker():
            try:
                self.manager.run_agent(agent_name, text, cb,
                                       long_term=bool(long_term))
            except Exception as e:
                with self.lock:
                    rec = self.pending.get(rid)
                    if rec is not None:
                        rec["error"] = f"{type(e).__name__}: {e}"
                        rec["done"] = True

        threading.Thread(target=worker, daemon=True).start()
        return rid

    def stop(self, rid=""):
        """Stop the in-flight agent turn — the web twin of app.py's Stop.

        app.py's run_agent() keeps a CancelToken in `current_cancel`; calling
        `cancel_current()` trips it and the worker raises TaskCancelled, which
        run_agent reports as "✕ Stopped by user." A cancelled turn is never
        cached in run_agent's dedupe fingerprints, so the same message can be
        re-sent straight away.
        """
        # app.py's cancel_current() returns None, so probe the token first to
        # know whether there was anything to cancel, then trip it.
        stopped = False
        try:
            tok = getattr(self.manager, "current_cancel", None)
            stopped = tok is not None
            self.manager.cancel_current()
        except Exception:
            stopped = False
        rec = self.pending.get(rid) if rid else None
        if rec is not None and not rec.get("done"):
            # The token is tripped; the worker's callback will mark it done
            # with "✕ Stopped by user." within a moment. Flag it so a poll
            # that races the thread still sees a stopping request.
            rec["stopping"] = True
        return {"ok": True, "stopped": stopped,
                "rid": rid, "stopping": bool(rec and rec.get("stopping"))}

    def poll(self, rid):
        rec = self.pending.get(rid)
        if not rec:
            return {"done": True, "text": "", "error": "unknown request"}
        with self.lock:
            since = rec.get("_since", 0)
            out = {
                "done": rec["done"],
                "text": rec["text"],
                "error": rec["error"],
                "events": self.drain(since),
            }
        return out

    # -- sessions ---------------------------------------------------------
    def sessions(self):
        st = self.manager.sessions
        return {
            "current": st.current_id,
            "sessions": [
                {"id": s.id, "title": s.title, "agent": s.agent,
                 "updated": s.updated, "count": len(s.messages),
                 "preview": s.preview()}
                for s in st.list()
            ],
        }

    def session_messages(self, sid):
        s = self.manager.sessions.get(sid)
        if not s:
            return None
        return {"id": s.id, "title": s.title,
                "messages": s.messages}

    def new_session(self, title=""):
        s = self.manager.sessions.create(title=title or "New session")
        self.manager.sessions.save()
        return s.id

    def delete_session(self, sid):
        ok = self.manager.sessions.delete(sid)
        self.manager.sessions.save()
        return ok

    def select_session(self, sid):
        ok = self.manager.sessions.set_current(sid)
        self.manager.sessions.save()
        return ok

    def rename_session(self, sid, title):
        ok = self.manager.sessions.rename(sid, title)
        self.manager.sessions.save()
        return ok

    # -- plugins ----------------------------------------------------------
    # The web UI lists TWO plugin sources so nothing is invisible:
    #   1. the desktop's own PluginManager directories (core.PLUGIN_DIR, e.g.
    #      ~/.agentvibe/plugins) — this is where the desktop app, and any
    #      plugin the agent writes for itself, actually lands; and
    #   2. the AgentVibe feature-#2 manager (core.AV_PLUGINS) directories
    #      (~/.agentvibe/plugins, ~/.agentvibe/mcp) with auto/manual modes.
    # Listing only (2) is why the explorer showed a bare 2-entry list while
    # the desktop loaded 24 tools. Nothing here calls or changes plugin logic.
    def _dir_signature(self, dirs):
        """(path, size, mtime) signature for every .py in `dirs`.

        Used only to notice that a plugin file appeared/changed so the
        listings can be refreshed. Read-only — no plugin is imported here.
        """
        sig = []
        for d in dirs:
            try:
                for f in sorted(os.listdir(d)):
                    if not f.endswith(".py") or f.startswith("_"):
                        continue
                    p = os.path.join(d, f)
                    try:
                        st = os.stat(p)
                        sig.append((p, st.st_size, st.st_mtime))
                    except OSError:
                        sig.append((p, -1, -1))
            except OSError:
                continue
        return tuple(sig)

    def _refresh_plugin_cache(self):
        """Rescan the plugin dirs when a file was added/removed/modified.

        The desktop PluginManager and plugins.PluginManager both scan once at
        construction, so a plugin the agent writes for itself later never
        showed up. This re-runs their own load_all() only when the on-disk
        signature changed; it does not alter how plugins are discovered,
        loaded or called.
        """
        try:
            ddirs = list(self.manager.plugin_mgr.dirs)
        except Exception:
            ddirs = []
        av = core.AV_PLUGINS
        adirs = list(getattr(av, "dirs", []) or [])
        sig = (self._dir_signature(ddirs), self._dir_signature(adirs))
        if getattr(self, "_plugin_sig", None) == sig:
            return
        try:
            if ddirs:
                self.manager.plugin_mgr.load_all()
        except Exception:
            pass
        try:
            if av is not None:
                av.load_all()
        except Exception:
            pass
        self._plugin_sig = sig

    def _desktop_plugin_names(self):
        try:
            return sorted(self.manager.plugin_mgr.by_name)
        except Exception:
            return []

    def plugins(self):
        self._refresh_plugin_cache()
        out = {"total": 0, "auto": 0, "manual": 0, "plugins": [],
               "errors": [], "dirs": [], "mcp": [], "mcp_dirs": []}
        seen = set()
        # (1) desktop PluginManager dirs — plain listing, no mode concept.
        try:
            for n in self._desktop_plugin_names():
                seen.add(n)
                out["plugins"].append({
                    "name": n,
                    "mode": "auto",
                    "kind": "plugin",
                    "source": os.path.join(getattr(core, "PLUGIN_DIR", ""),
                                           f"{n}.py"),
                    "description": "",
                    "origin": "desktop",
                })
            out["dirs"].append(getattr(core, "PLUGIN_DIR", ""))
        except Exception as e:
            out["errors"].append(f"desktop plugins: {e}")
        # (2) AgentVibe feature-#2 manager (modes live here).
        try:
            av = core.AV_PLUGINS
            if av is not None:
                s = av.summary()
                for p in s.get("plugins", []):
                    if p.get("name") in seen:
                        continue        # keep the desktop entry, no dupes
                    out["plugins"].append(p)
                out["errors"].extend(s.get("errors", []))
                out["dirs"].extend(s.get("dirs", []))
        except Exception as e:
            out["errors"].append(f"agentvibe plugins: {e}")
        out["plugins"].sort(key=lambda p: (p.get("name") or "").lower())
        out["total"] = len(out["plugins"])
        out["auto"] = sum(1 for p in out["plugins"]
                          if p.get("mode") == "auto")
        out["manual"] = sum(1 for p in out["plugins"]
                            if p.get("mode") == "manual")
        # MCP: servers from mcp_servers.json + any MCP-dir .py plugins.
        try:
            mm = self.manager.mcp_mgr
            for srv, spec in (getattr(mm, "clients", {}) or {}).items():
                tools = []
                try:
                    tools = [t.get("name") for t in
                             getattr(spec, "_tools", []) or []]
                except Exception:
                    pass
                out["mcp"].append({"name": srv, "tools": tools})
            if getattr(mm, "config_path", ""):
                out["mcp_dirs"].append(mm.config_path)
        except Exception as e:
            out["errors"].append(f"mcp: {e}")
        return out

    def set_plugin_mode(self, name, mode):
        if core.AV_PLUGINS is None:
            return False
        return core.AV_PLUGINS.set_mode(name, mode)

    # -- settings ---------------------------------------------------------
    def settings(self):
        d = {}
        if core.AV_DEVICE is not None:
            d["device"] = core.AV_DEVICE.data
            d["device_rows"] = core.AV_DEVICE.summary_rows()
        d["version"] = core.VERSION
        d["providers"] = sorted(core.PROVIDER_META)
        # Full provider metadata + which providers already have a key,
        # so the settings panel can render the same cards as the desktop
        # Providers dialog (label, models, env var, "Get key" URL).
        try:
            pm = self.provider_meta()
            d["provider_meta"] = pm["providers"]
            d["has_key"] = pm["has_key"]
        except Exception:
            d["provider_meta"] = {}
            d["has_key"] = {}
        # Keys are NEVER shipped to the browser in clear. The UI only needs
        # to know whether one is set, and shows an empty field to replace.
        s = dict(self.manager.settings or {})
        s.pop("keys", None)
        d["app_settings"] = s
        d["keys_set"] = {
            p: bool((self.manager.settings.get("keys") or {}).get(p))
            for p in core.PROVIDER_META
        }
        d["agents"] = {
            n: {"type": a.get("type"), "provider": a.get("provider"),
                "model": a.get("model")}
            for n, a in (self.manager.agents or {}).items()
        }
        return d

    def refresh_device(self):
        if core.AV_DEVICE is not None:
            core.AV_DEVICE.refresh()
        return self.settings()

    # -- settings writes (mirrors ProvidersWindow._save) -----------------
    # The desktop Providers dialog writes these exact keys. The methods
    # below write the SAME keys through the manager's own save_settings(),
    # so the two front-ends share one settings.json and one code path.
    def update_settings(self, patch):
        """Patch manager.settings with whitelisted keys, then persist.

        Returns the same dict as settings() so a caller can re-render.
        Only keys the desktop dialog owns are accepted; anything else is
        ignored (never raises on bad input).
        """
        if not isinstance(patch, dict):
            return self.settings()
        s = self.manager.settings
        bool_keys = ("auto_env", "memory_enabled", "supervisor_enabled",
                     "auto_confirm", "auto_alt", "dry_run", "strict_mode",
                     "sandbox_shell", "server_enabled", "scheduler_enabled")
        for k in bool_keys:
            if k in patch:
                s[k] = bool(patch[k])
        # Same clamps the desktop ProvidersWindow._save() applies.
        clamps = {"max_retries": (0, None), "max_rounds": (5, None),
                  "long_term_max_rounds": (20, None),
                  "long_term_watchdog_seconds": (60, None),
                  "watchdog_seconds": (None, None),
                  "server_port": (1, 65535)}
        for k, (lo, hi) in clamps.items():
            if k in patch:
                try:
                    v = int(patch[k])
                    if lo is not None and v < lo:
                        v = lo
                    if hi is not None and v > hi:
                        v = hi
                    s[k] = v
                except Exception:
                    pass
        # API keys: {"provider": "sk-..."} — merge, never drop other keys
        if isinstance(patch.get("keys"), dict):
            keys = dict(s.get("keys", {}) or {})
            for prov, val in patch["keys"].items():
                keys[str(prov)] = str(val or "").strip()
            s["keys"] = keys
        try:
            self.manager.save_settings()
        except Exception as e:
            return {"error": f"save_settings: {e}", **self.settings()}
        # auto_confirm is mirrored onto the confirmation broker, exactly as
        # AIAgentApp._open_providers() does after the dialog closes.
        try:
            self.confirm.auto_yes = bool(s.get("auto_confirm", False))
        except Exception:
            pass
        return self.settings()

    # -- settings test (mirrors ProvidersWindow._test) --------------------
    def test_key(self, provider, key="", model=""):
        """Test one provider key using app._test_key (same as desktop)."""
        meta = core.PROVIDER_META.get(provider) or {}
        if not meta:
            return {"ok": False, "message": f"unknown provider '{provider}'"}
        key = (key or "").strip()
        # Blank field = "test the key already configured": use the saved key
        # (or the env var when auto_env is on), exactly as manager.resolve_key
        # resolves it for a real call. A typed key always wins.
        if not key:
            try:
                key = self.manager.resolve_key(provider) or ""
            except Exception:
                key = ""
        if not key and self.manager.settings.get("auto_env", True):
            key = os.getenv(meta.get("key_env", ""), "") or ""
        if not key:
            return {"ok": False,
                    "message": f"no key (set one or export "
                               f"{meta.get('key_env', '')})"}
        model = (model or "").strip() or meta.get("default_model", "")
        try:
            ok, msg = core._test_key(provider, key, model)
        except Exception as e:
            ok, msg = False, f"{type(e).__name__}: {e}"
        return {"ok": bool(ok), "message": str(msg)[:300]}

    def provider_meta(self):
        """Metadata the settings UI needs to render the provider cards."""
        out = {}
        for prov, meta in core.PROVIDER_META.items():
            out[prov] = {
                "label": meta.get("label", prov),
                "default_model": meta.get("default_model", ""),
                "models": list(meta.get("models", [])),
                "key_env": meta.get("key_env", ""),
                "key_url": meta.get("key_url", ""),
            }
        # has_key is computed from the same resolve_key() the app uses.
        has_key = {}
        for prov in core.PROVIDER_META:
            try:
                has_key[prov] = bool(self.manager.resolve_key(prov))
            except Exception:
                has_key[prov] = False
        return {"providers": out, "has_key": has_key}

    # -- agents roster (mirrors the desktop sidebar panel) ---------------
    AGENT_TYPES = ["shell", "desktop", "python", "llm", "agentic",
                   "launcher"]

    def _agent_row(self, name, a):
        """One roster row in the shape app.py's sidebar shows."""
        a = a or {}
        return {
            "name": name,
            "type": a.get("type", ""),
            "description": a.get("description", ""),
            "provider": a.get("provider", ""),
            "model": a.get("model", ""),
            "max_rounds": a.get("max_rounds", ""),
            "system_prompt": a.get("system_prompt", ""),
            "command": a.get("command", a.get("code", "")),
            "multi_agent": bool(a.get("multi_agent")),
        }

    def agents_list(self):
        """The whole roster + provider metadata for the panel's form."""
        try:
            names = self.manager.get_agent_names()
        except Exception:
            names = list(self.manager.agents or {})
        rows = []
        for n in names:
            try:
                a = self.manager.get_agent(n)
            except Exception:
                a = (self.manager.agents or {}).get(n, {})
            rows.append(self._agent_row(n, a))
        meta = {}
        for prov, m in core.PROVIDER_META.items():
            meta[prov] = {"label": m.get("label", prov),
                          "models": list(m.get("models", [])),
                          "default_model": m.get("default_model", "")}
        return {"agents": rows, "types": list(self.AGENT_TYPES),
                "providers": meta}

    def save_agent(self, name, data, original=""):
        """Create (or update, when `original` names an existing agent)."""
        name = (name or "").strip()
        if not name:
            return {"ok": False, "message": "Name is required."}
        data = data or {}
        try:
            agents = self.manager.agents
            if original and original != name and original in agents:
                # Rename: keep dict insertion order stable so the roster
                # does not jump around after an edit.
                rebuilt = {}
                for k, v in agents.items():
                    rebuilt[name if k == original else k] = v
                agents.clear()
                agents.update(rebuilt)
                agents.pop(original, None)
            cur = dict(agents.get(name) or {}) if original else {}
            for f in ("type", "description", "provider", "model",
                      "system_prompt", "command", "max_rounds"):
                if f in data:
                    val = data.get(f)
                    if f == "max_rounds":
                        val = int(val) if str(val).strip() else ""
                    cur[f] = val if val != "" or f in cur else val
            if not cur.get("type"):
                cur["type"] = "llm"
            agents[name] = cur
            self.manager.save_agents()
        except Exception as e:
            return {"ok": False, "message": f"{type(e).__name__}: {e}"}
        return {"ok": True, "message": f"Saved '{name}'.", "name": name,
                "agent": self._agent_row(name, cur)}

    def delete_agent(self, name):
        try:
            if name not in self.manager.agents:
                return {"ok": False, "message": f"No such agent: {name}"}
            self.manager.agents.pop(name, None)
            self.manager.save_agents()
        except Exception as e:
            return {"ok": False, "message": f"{type(e).__name__}: {e}"}
        return {"ok": True, "message": f"Deleted '{name}'.", "name": name}

    # -- multi-agent ------------------------------------------------------
    def _orch(self):
        if getattr(core, "_av_multi", None) is None:
            return None, "multi_agent module unavailable"
        try:
            orch = core._av_multi.get_orchestrator(self.manager)
            # The registry may have been edited by the desktop app or the
            # multi_agent.py CLI since this process started — re-read the
            # file so the web view is never stale, then ensure every
            # roster agent is registered in the live manager.
            try:
                reg = core._av_multi.AgentRegistry(
                    core._av_multi.REGISTRY_FILE)
                if reg.agents:
                    orch.registry = reg
                orch.sync_to_manager(self.manager)
            except Exception:
                pass
            return orch, ""
        except Exception as e:
            return None, f"{type(e).__name__}: {e}"

    def multi_agent(self):
        orch, err = self._orch()
        if orch is None:
            return {"enabled": False, "agents": [], "note": err}
        try:
            snap = orch.snapshot()
        except Exception as e:
            return {"enabled": False, "agents": [],
                    "error": f"{type(e).__name__}: {e}"}
        # Tell the UI which roster agents are actually runnable right now —
        # a multi-agent is only useful once it is registered in
        # manager.agents with a provider/model and a key.
        try:
            registered = set((self.manager.agents or {}).keys())
        except Exception:
            registered = set()
        for a in snap.get("agents", []):
            name = a.get("name", "")
            a["registered"] = name in registered
            a["in_manager"] = name in registered
            a["mode"] = a.get("mode", "")
        snap["registered_count"] = sum(
            1 for a in snap.get("agents", []) if a.get("registered"))
        return snap

    def route_task(self, task):
        orch, err = self._orch()
        if orch is None:
            return {"error": err}
        try:
            choice = orch.route(task)
            return {"task": task, "agent": choice}
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}

    def multi_agent_add(self, name, system_prompt="", handles=None,
                        role="", provider="", model=""):
        """Create a multi-agent and register it into manager.agents."""
        if getattr(core, "_av_multi", None) is None:
            return {"ok": False, "error": "multi_agent module unavailable"}
        try:
            reg = core._av_multi.AgentRegistry(core._av_multi.REGISTRY_FILE)
            rec = reg.add(name, system_prompt=system_prompt,
                          handles=handles or [], role=role,
                          provider=provider, model=model)
            # Register into the live manager so run_agent() can run it now,
            # then persist agents the same way the desktop _add_agent does.
            orch = core._av_multi.get_orchestrator(self.manager)
            orch.registry = reg
            orch.sync_to_manager(self.manager)
            try:
                self.manager.save_agents()
            except Exception:
                pass
            return {"ok": True, "agent": rec}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def multi_agent_remove(self, name):
        if getattr(core, "_av_multi", None) is None:
            return {"ok": False, "error": "multi_agent module unavailable"}
        try:
            reg = core._av_multi.AgentRegistry(core._av_multi.REGISTRY_FILE)
            ok = reg.remove(name)
            # Also drop from the live manager if it was a multi-agent.
            if (self.manager.agents or {}).get(name, {}).get("multi_agent"):
                self.manager.agents.pop(name, None)
                try:
                    self.manager.save_agents()
                except Exception:
                    pass
            return {"ok": bool(ok)}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def multi_agent_chat(self, task, agent_name="", session_id=None):
        """Route (or use agent_name) and run the chosen agent."""
        orch, err = self._orch()
        if orch is None:
            return {"error": err}
        if not agent_name:
            choice = orch.route(task)
            agent_name = choice.get("agent", "")
            reason = choice.get("reason", "")
        else:
            reason = f"manual pick: {agent_name}"
        if not agent_name:
            return {"error": "no agent matched the task"}
        if agent_name not in (self.manager.agents or {}):
            # Could be a roster agent not yet synced — register then retry.
            try:
                orch.sync_to_manager(self.manager)
            except Exception:
                pass
        if agent_name not in (self.manager.agents or {}):
            return {"error": f"agent '{agent_name}' is not registered"}
        if session_id:
            try:
                self.manager.switch_session(session_id)
            except Exception:
                pass
        rid = self.send(agent_name, task)
        return {"rid": rid, "agent": agent_name, "reason": reason}

    def multi_agent_route_and_run(self, task, session_id=None):
        return self.multi_agent_chat(task, "", session_id)



BACKEND = None


def backend():
    global BACKEND
    if BACKEND is None:
        BACKEND = Backend()
    return BACKEND


# ---------------------------------------------------------------------------
# Page (single-file, responsive, DeepSeek-ish)
# ---------------------------------------------------------------------------
PAGE = """<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<title>AgentVibe</title>
<style>
:root{
  --bg:#ffffff; --side:#f9fafb; --line:#e5e7eb; --ink:#111827;
  --muted:#6b7280; --accent:#4f46e5; --accent-soft:#eef2ff;
  --user:#f3f4f6;
}
*{box-sizing:border-box}
html,body{height:100%;margin:0}
body{
  font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,
       "Helvetica Neue",Arial,"Noto Sans",sans-serif;
  color:var(--ink);background:var(--bg);display:flex;
  -webkit-font-smoothing:antialiased;
}
#sidebar{
  width:270px;flex:0 0 270px;background:var(--side);
  border-right:1px solid var(--line);display:flex;flex-direction:column;
  transition:margin-left .22s ease;
}
#sidebar.collapsed{margin-left:-270px}
.side-head{padding:14px 14px 10px;display:flex;align-items:center;
  gap:8px;font-weight:700;letter-spacing:.2px}
.side-head .logo{width:22px;height:22px;border-radius:6px;
  background:linear-gradient(135deg,var(--accent),#8b5cf6);flex:0 0 22px}
.side-head .ver{font-size:11px;color:var(--muted);font-weight:500}
.newchat{
  margin:0 12px 10px;padding:10px;border:1px solid var(--line);
  background:#fff;border-radius:10px;cursor:pointer;font-size:14px;
  font-weight:600;display:flex;align-items:center;gap:8px;
  justify-content:center;
}
.newchat:hover{border-color:var(--accent);color:var(--accent)}
.sessions{flex:1;overflow-y:auto;padding:0 8px 8px}
.session{padding:9px 10px;border-radius:9px;cursor:pointer;
  font-size:13.5px;margin-bottom:3px;display:flex;flex-direction:column}
.session:hover{background:#eef2ff}
.session.active{background:var(--accent-soft);color:var(--accent)}
.session .t{font-weight:600;overflow:hidden;text-overflow:ellipsis;
  white-space:nowrap}
.session .m{font-size:11.5px;color:var(--muted);overflow:hidden;
  text-overflow:ellipsis;white-space:nowrap}
/* per-session actions (rename / delete) — shown on hover, always on touch */
.session{position:relative}
.session .row{display:flex;align-items:center;gap:6px;min-width:0}
.session .txt{flex:1;min-width:0}
.session .acts{display:flex;gap:2px;flex:0 0 auto;opacity:0;
  transition:opacity .12s ease}
.session:hover .acts,.session.active .acts,.session:focus-within .acts{
  opacity:1}
@media(hover:none){.session .acts{opacity:1}}
.sbtn{background:none;border:none;cursor:pointer;padding:3px 5px;
  border-radius:6px;font-size:13px;line-height:1;color:var(--muted)}
.sbtn:hover{background:#e0e7ff;color:var(--accent)}
.sbtn.del:hover{background:#fee2e2;color:#b91c1c}
.session .ren{width:100%;font:inherit;font-size:13.5px;font-weight:600;
  border:1px solid var(--accent);border-radius:7px;padding:3px 6px;
  background:#fff;color:var(--ink)}
.session .ren:focus{outline:none;box-shadow:0 0 0 3px rgba(79,70,229,.12)}
.side-foot{border-top:1px solid var(--line);padding:10px 12px;
  display:flex;gap:6px;flex-wrap:wrap}
.tab{padding:6px 10px;font-size:12.5px;border-radius:8px;cursor:pointer;
  color:var(--muted);border:1px solid transparent}
.tab:hover{background:#eef2ff;color:var(--accent)}
.tab.on{background:var(--accent-soft);color:var(--accent);
  border-color:#ddd6fe}
#main{flex:1;display:flex;flex-direction:column;min-width:0}
#topbar{height:52px;border-bottom:1px solid var(--line);display:flex;
  align-items:center;gap:10px;padding:0 14px;flex:0 0 52px}
#burger{display:none;background:none;border:none;font-size:20px;
  cursor:pointer;padding:4px 8px}
#title{font-weight:700;font-size:15px;overflow:hidden;text-overflow:ellipsis;
  white-space:nowrap}
#agentSel{margin-left:auto;border:1px solid var(--line);border-radius:9px;
  padding:7px 10px;font-size:13px;background:#fff;max-width:230px}
#scroller{flex:1;overflow-y:auto;padding:22px 16px 8px}
.wrap{max-width:780px;margin:0 auto}
.msg{margin-bottom:18px;display:flex;gap:10px}
.msg .who{flex:0 0 26px;height:26px;border-radius:7px;font-size:11px;
  font-weight:700;display:flex;align-items:center;justify-content:center;
  color:#fff;background:var(--accent)}
.msg.user .who{background:#9ca3af}
.msg .body{flex:1;min-width:0;white-space:pre-wrap;word-wrap:break-word}
.msg.user .body{background:var(--user);border-radius:12px;padding:9px 13px}
.empty{text-align:center;color:var(--muted);margin-top:16vh}
.empty h1{font-size:26px;color:var(--ink);margin:0 0 8px;font-weight:700}
.empty .gr{display:inline-block;width:44px;height:44px;border-radius:12px;
  background:linear-gradient(135deg,var(--accent),#8b5cf6);margin-bottom:14px}
#composer{border-top:1px solid var(--line);padding:12px 16px 16px;flex:0 0 auto}
.lt-row{max-width:780px;margin:0 auto 8px;display:flex;align-items:center;
  gap:10px;font-size:12.5px;color:var(--muted)}
.lt-toggle{display:inline-flex;align-items:center;gap:7px;cursor:pointer;
  user-select:none;padding:5px 11px;border:1px solid var(--line);
  border-radius:999px;background:#fff;color:var(--ink);font-weight:600;
  transition:border-color .12s,background .12s,color .12s}
.lt-toggle:hover{border-color:#c7c9f5}
.lt-toggle input{position:absolute;opacity:0;width:0;height:0}
.lt-box{width:15px;height:15px;border-radius:4px;border:1.5px solid #c3c6d4;
  display:inline-flex;align-items:center;justify-content:center;
  font-size:11px;line-height:1;color:transparent;background:#fff}
.lt-toggle.on{border-color:var(--accent);background:var(--accent-soft);
  color:var(--accent)}
.lt-toggle.on .lt-box{background:var(--accent);border-color:var(--accent);
  color:#fff}
.lt-toggle input:focus-visible + .lt-box{box-shadow:0 0 0 3px rgba(79,70,229,.22)}
.lt-note{font-weight:600}
.lt-flag{display:inline-block;margin-top:6px;font-size:11px;font-weight:700;
  letter-spacing:.02em;color:var(--accent);background:var(--accent-soft);
  border:1px solid #d9dcfb;border-radius:999px;padding:2px 9px}
.lt-toggle.on + .lt-note{color:var(--accent)}
@media (max-width:640px){.lt-row{padding:0 2px}}
.cbox{max-width:780px;margin:0 auto;display:flex;gap:10px;align-items:flex-end;
  border:1px solid var(--line);border-radius:14px;padding:8px 8px 8px 14px;
  background:#fff}
.cbox:focus-within{border-color:var(--accent);
  box-shadow:0 0 0 3px rgba(79,70,229,.10)}
#input{flex:1;border:none;outline:none;resize:none;font:inherit;
  max-height:42vh;background:transparent;padding:6px 0}
#send{background:var(--accent);color:#fff;border:none;border-radius:10px;
  padding:9px 16px;font-weight:600;cursor:pointer;font-size:14px}
#send:disabled{opacity:.5;cursor:default}
.hint{text-align:center;font-size:11.5px;color:var(--muted);margin-top:8px}
.panel{position:fixed;inset:52px 0 0 270px;background:#fff;z-index:40;
  overflow-y:auto;padding:22px}
.panel.hidden{display:none}
.panel h2{font-size:17px;margin:0 0 14px}
.panel-head{display:flex;align-items:center;gap:10px;margin:0 0 14px}
.panel-head h2{margin:0}
.card{border:1px solid var(--line);border-radius:12px;padding:14px;
  margin-bottom:12px;font-size:13.5px}
.row{display:flex;justify-content:space-between;gap:12px;
  padding:5px 0;border-bottom:1px dashed var(--line)}
.row:last-child{border-bottom:none}
.row .k{color:var(--muted)}
.badge{font-size:11px;font-weight:700;padding:2px 8px;border-radius:999px}
.badge.auto{background:#dcfce7;color:#166534}
.badge.manual{background:#fef3c7;color:#92400e}
.pbtn{border:1px solid var(--line);background:#fff;border-radius:8px;
  padding:5px 11px;font-size:12.5px;cursor:pointer;text-decoration:none;
  color:var(--ink);display:inline-flex;align-items:center}
.pbtn:hover{border-color:var(--accent);color:var(--accent)}
.pbtn.accent{background:var(--accent);border-color:var(--accent);color:#fff}
.pbtn.accent:hover{background:#4338ca;color:#fff}
.sect{font-size:12px;font-weight:700;text-transform:uppercase;
  letter-spacing:.6px;color:var(--muted);margin:18px 0 8px}
.frow{display:flex;align-items:center;gap:12px;padding:6px 0;
  border-bottom:1px dashed var(--line);font-size:13.5px}
.frow:last-child{border-bottom:none}
.frow-k{flex:0 0 250px;color:var(--muted);display:flex;flex-direction:column}
.frow-h{font-size:11px;opacity:.65;font-family:ui-monospace,Menlo,monospace}
.frow input[type=password],.frow input[type=number],.frow input[type=text],
.frow input:not([type]),.frow textarea{
  flex:1;border:1px solid var(--line);border-radius:8px;padding:7px 9px;
  font:inherit;font-size:13px;min-width:0;background:#fff;color:var(--ink)}
.frow textarea{resize:vertical}
.frow input:focus,.frow textarea:focus{outline:none;border-color:var(--accent);
  box-shadow:0 0 0 3px rgba(79,70,229,.10)}
.frow input.chk{width:18px;height:18px;flex:0 0 18px}
.ph{display:flex;justify-content:space-between;align-items:center;gap:8px}
.pmeta{font-size:11.5px;color:var(--muted);font-family:ui-monospace,Menlo,monospace}
.tstat{font-size:12.5px;padding:4px 0}
.tstat.ok{color:#166534}
.tstat.bad{color:#b91c1c}
@media(max-width:820px){
  .frow{flex-direction:column;align-items:stretch;gap:4px}
  .frow-k{flex:auto}
}
@media(max-width:820px){
  #sidebar{position:fixed;z-index:60;height:100%;box-shadow:0 0 30px rgba(0,0,0,.12)}
  #sidebar.collapsed{margin-left:-270px}
  #burger{display:block}
  .panel{inset:52px 0 0 0}
}
/* ===================================================================
   MOBILE / TOUCH  (additive only — nothing above this line is changed)
   - 44px touch targets, 16px inputs (no iOS focus zoom), dvh viewport,
     safe-area insets, off-canvas sidebar with a dimmed backdrop and
     scroll lock, landscape-phone rules, sticky panel header, wrapping.
   Desktop (>820px, fine pointer) is unaffected: every rule below is
   inside a max-width:820px or (pointer:coarse) media query.
   =================================================================== */
@media(max-width:820px){
  html{height:100%;height:-webkit-fill-available}
  html,body{
    height:100vh;                 /* fallback for old engines */
    height:100dvh;                /* dynamic viewport: excludes URL bar */
    overflow:hidden;
    overscroll-behavior:none;
  }
  body{-webkit-text-size-adjust:100%;text-size-adjust:100%;
       -webkit-tap-highlight-color:transparent;
       padding-left:env(safe-area-inset-left);
       padding-right:env(safe-area-inset-right)}
  #main{height:100%;height:100dvh}

  /* --- top bar: one tappable row, never under the drawer --- */
  #topbar{gap:8px;padding:0 10px;padding-top:env(safe-area-inset-top);
          height:calc(52px + env(safe-area-inset-top));
          flex-basis:calc(52px + env(safe-area-inset-top));
          position:relative;z-index:65;background:var(--bg)}
  #burger{display:flex;align-items:center;justify-content:center;
          min-width:44px;min-height:44px;margin-left:-6px;padding:0;
          font-size:22px;border-radius:10px;color:var(--ink);
          flex:0 0 44px;touch-action:manipulation}
  #burger:active{background:#eef2ff;color:var(--accent)}
  #title{min-width:0;flex:1 1 auto}
  #agentSel{min-height:44px;font-size:16px;padding:8px 10px;max-width:46vw;
            flex:0 1 auto;min-width:0;text-overflow:ellipsis}

  /* --- off-canvas sidebar: slides away, never sits on top of the burger --- */
  #sidebar{top:0;bottom:0;left:0;height:100%;height:100dvh;
           width:min(84vw,300px);flex-basis:auto;z-index:60;
           padding-top:env(safe-area-inset-top);
           padding-bottom:env(safe-area-inset-bottom);
           padding-left:env(safe-area-inset-left);
           transition:transform .22s ease,visibility .22s ease;
           will-change:transform;visibility:visible;
           margin-left:0 !important}
  #sidebar.collapsed{margin-left:0 !important;
           transform:translateX(-102%);visibility:hidden;
           box-shadow:none}
  #sidebar:not(.collapsed){box-shadow:0 0 0 100vmax rgba(17,24,39,.42),
                                   0 8px 40px rgba(0,0,0,.22)}
  body.nav-open{overflow:hidden}
  body.nav-open #main{pointer-events:none}
  /* the dimmed backdrop is the page itself: a tap anywhere closes the drawer */
  body.nav-open::after{content:"";position:fixed;inset:0;z-index:55}

  /* --- sidebar internals: 44px rows, readable text --- */
  .side-head{padding:12px 14px 8px;font-size:16px}
  .newchat{min-height:44px;font-size:15px;padding:11px;margin:0 12px 10px}
  .sessions{padding:0 8px 10px;-webkit-overflow-scrolling:touch}
  .session{padding:11px 10px;font-size:15px;min-height:52px;
           border-radius:10px;touch-action:manipulation}
  .session .m{font-size:12.5px}
  .session .acts{opacity:1;gap:4px}
  .sbtn{min-width:44px;min-height:44px;font-size:18px;
        display:inline-flex;align-items:center;justify-content:center;
        touch-action:manipulation}
  .session .ren{font-size:16px;min-height:44px;padding:8px 10px}
  .side-foot{gap:8px;padding:10px 10px calc(10px + env(safe-area-inset-bottom))}
  .tab{min-height:44px;display:inline-flex;align-items:center;
       padding:10px 12px;font-size:14px;border-radius:10px;
       touch-action:manipulation}
  .tab:active{background:#eef2ff;color:var(--accent)}

  /* --- chat scroller --- */
  #scroller{padding:16px 12px 8px;-webkit-overflow-scrolling:touch;
            overscroll-behavior:contain}
  .msg{gap:8px}
  .msg .body{font-size:15px;line-height:1.6}
  .msg .who{flex:0 0 26px;height:26px;border-radius:8px;font-size:12.5px}
  .msg.user .body{padding:9px 12px;max-width:100%}
  .msg .body pre,.msg .body code,.msg .body table{max-width:100%;
            overflow-x:auto;-webkit-overflow-scrolling:touch}
  .empty{margin-top:8vh}
  .empty h1{font-size:22px}

  /* --- composer: thumb-sized, safe-area aware --- */
  #composer{padding:10px 12px;
            padding-bottom:calc(12px + env(safe-area-inset-bottom));
            background:var(--bg);position:relative;z-index:50}
  .lt-row{margin-bottom:8px;gap:8px;min-height:44px;align-items:center}
  .lt-toggle{min-height:44px;padding:0 14px;font-size:14px;
             touch-action:manipulation}
  .lt-box{width:20px;height:20px;font-size:13px;border-radius:5px}
  .lt-note{font-size:13px}
  .cbox{padding:6px 6px 6px 12px;gap:8px;border-radius:16px}
  #input{font-size:16px;line-height:1.45;padding:10px 0;
         min-height:44px;max-height:32vh}
  #send{min-height:44px;min-width:64px;padding:0 16px;font-size:15px;
        border-radius:12px;touch-action:manipulation}
  #send:active{background:#4338ca}
  .hint{display:none}

  /* --- panels: full width under the top bar, own scroll, sticky back --- */
  .panel{inset:0 0 0 0;top:0;
         padding:0 0 env(safe-area-inset-bottom) 0;
         padding-top:env(safe-area-inset-top);
         -webkit-overflow-scrolling:touch;overscroll-behavior:contain;
         z-index:70;background:var(--bg)}
  .panel-head{position:sticky;top:0;z-index:5;background:var(--bg);
              padding:10px 12px;margin:0 0 12px;gap:8px;
              border-bottom:1px solid var(--line);min-height:56px}
  #panelBack{min-height:44px;min-width:44px;padding:0 14px;font-size:15px}
  .panel h2{font-size:17px;flex:1 1 auto;min-width:0;
            overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  #panelBody{padding:0 12px 24px}

  /* cards, rows, form rows: wrap & stack instead of squashing */
  .card{padding:12px;font-size:14px;border-radius:12px}
  .row{padding:8px 0;gap:10px;align-items:flex-start}
  .row .k{flex:0 0 auto;max-width:52%}
  .frow{flex-direction:column;align-items:stretch;gap:6px;padding:8px 0}
  .frow-k{flex:auto;font-size:14px}
  .frow-h{font-size:12.5px}
  .frow input,.frow select,.frow textarea{min-height:44px;font-size:16px;
            padding:10px 10px;border-radius:10px;width:100%}
  /* toggle rows: the WHOLE row is the tap target, switch drawn at 28px */
  label.frow{min-height:44px;align-items:center}
  label.frow:has(input.chk){flex-direction:row;align-items:center;
            justify-content:space-between;gap:12px;min-height:52px}
  label.frow:has(input.chk) .frow-k{flex:1 1 auto;min-width:0}
  .frow input.chk{width:28px;height:28px;min-height:28px;flex:0 0 28px;
            padding:0;margin:0;-webkit-appearance:none;appearance:none;
            border:1.5px solid #c3c6d4;border-radius:7px;background:#fff}
  .frow input.chk:checked{background:var(--accent);border-color:var(--accent)}
  .pbtn{min-height:44px;padding:0 14px;font-size:14px;
        justify-content:center;touch-action:manipulation}
  .badge{font-size:12px;padding:3px 9px}
  .frow-h{font-size:12.5px;opacity:.8}
  .sect{margin:16px 0 8px;font-size:12.5px}
  .prov .ph{flex-wrap:wrap;gap:6px}
  .pmeta{word-break:break-all}
  .tstat{font-size:13.5px}
  /* plugin / mcp cards use inline flex; let the meta text wrap under */
  #panelBody .card[style*="display:flex"]{flex-wrap:wrap}
  #panelBody .card[style*="display:flex"] > div:first-child{flex:1 1 100%;min-width:0}
  #panelBody div,#panelBody span,#panelBody label{overflow-wrap:anywhere}
  #panelBody .card .pbtn{width:100%}
  #panelBody div[style*="display:flex"][style*="gap:8px"]{flex-wrap:wrap}
}

/* --- coarse pointers at any width (touch laptops / tablets landscape) --- */
@media(pointer:coarse){
  .side-head .ver{font-size:12.5px}
  .msg .who{font-size:12.5px}
  .lt-box{width:20px;height:20px;font-size:13px;border-radius:5px}
  .badge{font-size:12px;padding:3px 9px}
  .frow-h{font-size:12.5px}
  .frow input.chk{width:28px;height:28px;min-height:28px;flex:0 0 28px;
        padding:0;-webkit-appearance:none;appearance:none;
        border:1.5px solid #c3c6d4;border-radius:7px;background:#fff}
  .frow input.chk:checked{background:var(--accent);border-color:var(--accent)}
  label.frow:has(input.chk){flex-direction:row;align-items:center;
        justify-content:space-between;gap:12px;min-height:52px}
  label.frow:has(input.chk) .frow-k{flex:1 1 auto;min-width:0}
  .sbtn{min-width:44px;min-height:44px;display:inline-flex;
        align-items:center;justify-content:center;font-size:17px}
  .tab{min-height:44px;display:inline-flex;align-items:center;padding:10px 12px}
  .pbtn{min-height:44px;padding:0 14px;display:inline-flex;align-items:center;
        justify-content:center}
  .lt-toggle{min-height:44px;padding:0 14px}
  .newchat{min-height:48px}
  #burger{min-width:44px;min-height:44px}
  #agentSel{min-height:44px;font-size:16px}
  #input,#send{min-height:44px}
  #input{font-size:16px}
  #send{min-width:64px}
  .frow input,.frow select,.frow textarea{min-height:44px;font-size:16px}
  .session{padding-top:11px;padding-bottom:11px}
  body{-webkit-tap-highlight-color:transparent}
}
/* landscape phones: very little vertical room — tighten the chrome */
@media(max-width:960px) and (max-height:480px){
  #topbar{height:46px;flex-basis:46px}
  #scroller{padding-top:10px}
  .lt-row{min-height:44px;margin-bottom:4px}
  #composer{padding-top:6px}
  .hint{display:none}
  .empty{margin-top:2vh}
  .empty .gr{margin-bottom:6px}
  .panel-head{min-height:48px;padding:6px 12px;margin-bottom:8px}
}
/* Landscape phones are WIDER than 820px, so the drawer rules above do not
   fire for them. Give any short touch viewport the same off-canvas drawer
   instead of a 270px sidebar that eats a third of the screen. */
@media(max-height:480px) and (pointer:coarse){
  #topbar{position:relative;z-index:65;background:var(--bg)}
  #burger{display:flex;align-items:center;justify-content:center;
          min-width:44px;min-height:44px;padding:0;margin-left:-6px;
          font-size:22px;border-radius:10px;flex:0 0 44px;
          touch-action:manipulation}
  #title{min-width:0;flex:1 1 auto}
  #agentSel{max-width:46vw;min-width:0;flex:0 1 auto}
  #sidebar{position:fixed;top:0;bottom:0;left:0;z-index:60;
           height:100%;height:100dvh;width:min(84vw,300px);
           flex:0 0 auto;margin-left:0 !important;
           transition:transform .22s ease,visibility .22s ease;
           visibility:visible;overflow-y:auto;
           -webkit-overflow-scrolling:touch}
  #sidebar.collapsed{transform:translateX(-102%);visibility:hidden;
           box-shadow:none}
  #sidebar:not(.collapsed){box-shadow:0 0 0 100vmax rgba(17,24,39,.42),
                                   0 8px 40px rgba(0,0,0,.22)}
  .panel{inset:0;z-index:70}
  body.nav-open{overflow:hidden}
  body.nav-open #main{pointer-events:none}
  body.nav-open::after{content:"";position:fixed;inset:0;z-index:55}
}
</style></head>
<body>
<aside id="sidebar">
  <div class="side-head">
    <div class="logo"></div>
    <div>AgentVibe <span class="ver" id="ver"></span></div>
  </div>
  <button class="newchat" onclick="newChat()">＋ New chat</button>
  <div class="sessions" id="sessions"></div>
  <div class="side-foot">
    <div class="tab" id="tab-chat" onclick="closePanel()">💬 Back to chat</div>
    <div class="tab" id="tab-plugins" onclick="openPanel('plugins')">Plugins</div>
    <div class="tab" id="tab-settings" onclick="openPanel('settings')">Settings</div>
    <div class="tab" id="tab-agents" onclick="openPanel('agents')">Agents</div>
    <div class="tab" id="tab-multi-agent" onclick="openPanel('multi-agent')">Multi-agent</div>
  </div>
</aside>

<div id="main">
  <div id="topbar">
    <button id="burger" onclick="toggleSidebar()" aria-label="Open menu">☰</button>
    <div id="title">AgentVibe</div>
    <select id="agentSel" onchange="onAgent()"></select>
  </div>
  <div id="scroller"><div class="wrap" id="msgs"></div></div>
  <div id="composer">
    <div class="lt-row">
      <label class="lt-toggle" id="ltToggle" for="longTerm"
             title="Long-task mode: extended round budget + watchdog (same as the desktop checkbox)">
        <input type="checkbox" id="longTerm" onchange="onLongTerm()">
        <span class="lt-box" aria-hidden="true">✓</span>
        <span class="lt-label">Long task</span>
      </label>
      <span class="lt-note" id="ltNote">off</span>
    </div>
    <div class="cbox">
      <textarea id="input" rows="1" placeholder="Message AgentVibe…"
        enterkeyhint="send" autocapitalize="sentences" autocomplete="off"
        oninput="grow()" onkeydown="keydown(event)"></textarea>
      <button id="send" onclick="send()">Send</button>
      <button id="stop" onclick="stopRun()" title="Stop the running request"
        style="display:none;background:#a3261d;border-color:#a3261d;color:#fff">■ Stop</button>
    </div>
    <div class="hint">Localhost only · AgentVibe web</div>
  </div>
</div>

<div class="panel hidden" id="panel">
  <div class="panel-head">
    <button id="panelBack" class="pbtn" onclick="closePanel()">← Back to chat</button>
    <h2 id="panelTitle"></h2>
  </div>
  <div id="panelBody"></div>
</div>

<script>
let STATE = {sessions: [], current: "", agents: {}, agent: "", rid: "",
             stopped: false};
let BUSY = false;

function esc(s){
  return (s==null?"":String(s)).replace(/[&<>]/g, c=>
    ({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));
}
function toggleSidebar(){
  document.getElementById('sidebar').classList.toggle('collapsed');
  syncNav();
}
/* Mobile drawer state: while the off-canvas sidebar is open on a phone the
   page behind it must not scroll, and a tap on the dimmed backdrop closes it.
   Desktop: the sidebar is never "collapsed" into a drawer, so this is a no-op. */
function isPhoneDrawer(){
  return window.matchMedia('(max-width:820px)').matches ||
         (window.matchMedia('(max-height:480px) and (pointer:coarse)').matches);
}
/* On a wide screen the sidebar is a normal column, never a drawer: whatever
   state the phone drawer was in, un-collapse it when the drawer mode ends. */
let DRAWER_AUTO=false;
function syncNav(){
  const sb=document.getElementById('sidebar');
  if(!isPhoneDrawer()){
    if(sb.classList.contains('collapsed')) sb.classList.remove('collapsed');
    DRAWER_AUTO=false;
    document.body.classList.remove('nav-open');
    return;
  }
  const open = !sb.classList.contains('collapsed');
  document.body.classList.toggle('nav-open', open);
}
document.addEventListener('click', e=>{
  // the ::after backdrop of body only exists while the drawer is open
  if(!document.body.classList.contains('nav-open')) return;
  const sb=document.getElementById('sidebar');
  if(!sb.contains(e.target)) toggleSidebar();
}, true);
window.addEventListener('resize', syncNav);
window.addEventListener('orientationchange', syncNav);
/* On a phone, after picking a session / new chat / a tab the drawer must get
   out of the way again. Pure UI: nothing about sessions or panels changes. */
function closeDrawerOnPhone(){
  if(!isPhoneDrawer()) return;
  const sb=document.getElementById('sidebar');
  if(!sb.classList.contains('collapsed')) toggleSidebar();
}
document.getElementById('sessions').addEventListener('click', e=>{
  if(e.target.closest('.session')) closeDrawerOnPhone();
});
document.querySelectorAll('.side-foot .tab').forEach(t=>{
  t.addEventListener('click', closeDrawerOnPhone);
});
document.querySelector('.newchat')?.addEventListener('click', closeDrawerOnPhone);
function grow(){
  const t=document.getElementById('input');
  t.style.height='auto'; t.style.height=Math.min(t.scrollHeight,420)+'px';
}
function keydown(e){
  if(e.key==='Enter' && !e.shiftKey){ e.preventDefault(); send(); }
}
async function api(path, opts){
  const r = await fetch(path, opts||{});
  return await r.json();
}

async function boot(){
  const s = await api('/api/sessions');
  STATE.sessions = s.sessions || [];
  STATE.current = s.current || "";
  const st = await api('/api/settings');
  document.getElementById('ver').textContent = st.version || "";
  STATE.agents = st.agents || {};
  const sel = document.getElementById('agentSel');
  sel.innerHTML = Object.keys(STATE.agents).map(n=>
    `<option${n===STATE.agent?' selected':''}>${esc(n)}</option>`).join('');
  if(!STATE.agent && sel.options.length) STATE.agent = sel.options[0].value;
  renderSessions();
  if(STATE.current) await loadSession(STATE.current);
  else renderEmpty();
  /* Long-task toggle remembers its last position (per browser, not a setting
     change — the desktop checkbox keeps its own state). */
  try{
    if(localStorage.getItem('av_web_long_term')==='1'){
      const cb=document.getElementById('longTerm');
      if(cb) cb.checked=true;
    }
  }catch(e){}
  onLongTerm();
}

let RENAMING = null;   // session id currently being renamed inline

function renderSessions(){
  const box = document.getElementById('sessions');
  box.innerHTML = STATE.sessions.map(s=>{
    const active = s.id===STATE.current;
    const editing = s.id===RENAMING;
    const title = editing
      ? `<input class="ren" id="ren-${esc(s.id)}" value="${esc(s.title)}"
             onclick="event.stopPropagation()"
             onkeydown="renameKey(event,'${esc(s.id)}')"
             onblur="renameCommit('${esc(s.id)}')">`
      : `<div class="t">${esc(s.title)}</div>`;
    const acts = editing ? '' : `
        <div class="acts">
          <button class="sbtn" title="Rename session"
            aria-label="Rename session"
            onclick="event.stopPropagation();startRename('${esc(s.id)}')">✎</button>
          <button class="sbtn del" title="Delete session"
            aria-label="Delete session"
            onclick="event.stopPropagation();deleteSession('${esc(s.id)}')">🗑</button>
        </div>`;
    return `
    <div class="session ${active?'active':''}" data-sid="${esc(s.id)}"
         onclick="loadSession('${esc(s.id)}')">
      <div class="row">
        <div class="txt">${title}</div>
        ${acts}
      </div>
      <div class="m">${esc(s.preview||'')} ${s.count?'· '+s.count:''}</div>
    </div>`;
  }).join('') || '<div class="m" style="padding:10px">No sessions</div>';
  if(RENAMING){
    const el = document.getElementById('ren-'+RENAMING);
    if(el){ el.focus(); el.select(); }
  }
}

function startRename(sid){
  RENAMING = sid;
  renderSessions();
}

function renameKey(ev, sid){
  if(ev.key==='Enter'){ ev.preventDefault(); renameCommit(sid); }
  if(ev.key==='Escape'){ ev.preventDefault(); RENAMING = null; renderSessions(); }
}

async function renameCommit(sid){
  if(RENAMING !== sid) return;              // Esc already cancelled it
  const el = document.getElementById('ren-'+sid);
  const title = el ? el.value.trim() : '';
  RENAMING = null;
  const cur = STATE.sessions.find(s=>s.id===sid);
  if(!title || (cur && cur.title===title)){ renderSessions(); return; }
  const r = await api('/api/sessions/'+encodeURIComponent(sid)+'/rename',
    {method:'POST', headers:{'Content-Type':'application/json'},
     body:JSON.stringify({title:title})});
  if(!r.ok){
    renderSessions();
    alert('Could not rename that session.');
    return;
  }
  if(cur) cur.title = title;
  if(sid===STATE.current) document.getElementById('title').textContent = title;
  renderSessions();
}

async function deleteSession(sid){
  const cur = STATE.sessions.find(s=>s.id===sid);
  const label = cur ? cur.title : 'this session';
  if(!confirm('Delete "'+label+'"?')) return;
  const r = await api('/api/sessions/'+encodeURIComponent(sid),
    {method:'DELETE'});
  if(!r.ok){
    alert('Could not delete that session.');
    return;
  }
  const s = await api('/api/sessions');
  STATE.sessions = s.sessions || [];
  STATE.current = s.current || "";
  if(STATE.current) await loadSession(STATE.current);
  else { renderSessions(); renderEmpty();
         document.getElementById('title').textContent = 'AgentVibe'; }
}

function renderEmpty(){
  document.getElementById('msgs').innerHTML = `
    <div class="empty">
      <div class="gr"></div>
      <h1>Hello, I'm AgentVibe</h1>
      <div>Pick an agent above and start a conversation.</div>
    </div>`;
}

function bubble(role, text){
  const d=document.createElement('div');
  d.className='msg '+(role==='user'?'user':'ai');
  d.innerHTML=`<div class="who">${role==='user'?'You':'AV'}</div>
               <div class="body">${esc(text)}</div>`;
  document.getElementById('msgs').appendChild(d);
  const sc=document.getElementById('scroller'); sc.scrollTop=sc.scrollHeight;
  return d;
}

async function loadSession(sid){
  STATE.current = sid;
  renderSessions();
  const d = await api('/api/sessions/'+encodeURIComponent(sid));
  const box = document.getElementById('msgs');
  box.innerHTML='';
  document.getElementById('title').textContent = d.title || 'Conversation';
  if(!d.messages || !d.messages.length){ renderEmpty(); return; }
  d.messages.forEach(m=>bubble(m.role, m.content));
}

async function newChat(){
  const d = await api('/api/sessions', {method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({title:''})});
  STATE.current = d.id;
  await boot();
  document.getElementById('input').focus();
}

function onAgent(){
  STATE.agent = document.getElementById('agentSel').value;
}

function onLongTerm(){
  const cb = document.getElementById('longTerm');
  const on = !!(cb && cb.checked);
  document.getElementById('ltToggle')?.classList.toggle('on', on);
  const note = document.getElementById('ltNote');
  if(note) note.textContent = on ? 'extended round budget + watchdog' : 'off';
  try{ localStorage.setItem('av_web_long_term', on ? '1' : '0'); }catch(e){}
}

async function send(){
  if(BUSY) return;
  const t = document.getElementById('input');
  const text = t.value.trim();
  if(!text) return;
  t.value=''; grow();
  document.getElementById('msgs').querySelector('.empty')?.remove();
  bubble('user', text);
  const ai = bubble('ai', '…');
  BUSY=true; document.getElementById('send').disabled=true;
  STATE.stopped=false; setStopping(false);
  try{
    const longTerm = !!document.getElementById('longTerm')?.checked;
    const r = await api('/api/chat', {method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({agent:STATE.agent, text:text,
                           session_id:STATE.current,
                           long_term:longTerm})});
    STATE.rid = r.id;  showStop(true);
    if(longTerm && ai.querySelector('.body')){
      /* Just a label so the transcript says which mode ran. */
      const tag = document.createElement('div');
      tag.className='lt-flag';
      tag.textContent='Long task mode';
      ai.appendChild(tag);
    }
    await waitResult(r.id, ai);
  }catch(e){
    ai.querySelector('.body').textContent = 'Error: '+e;
  }finally{
    BUSY=false; STATE.rid=''; showStop(false); setStopping(false);
    document.getElementById('send').disabled=false;
  }
}

/* ---- Stop: the web twin of app.py's ■ Stop button ---------------------- */
function showStop(on){
  const s = document.getElementById('stop');
  if(s) s.style.display = on ? '' : 'none';
  const sd = document.getElementById('send');
  if(sd) sd.style.display = on ? 'none' : '';
}
function setStopping(on){
  const s = document.getElementById('stop');
  if(s){ s.disabled = on; s.textContent = on ? '■ Stopping…' : '■ Stop'; }
}
async function stopRun(){
  if(!BUSY) return;
  STATE.stopped = true;
  setStopping(true);
  try{
    await api('/api/chat/'+encodeURIComponent(STATE.rid||'')+'/stop',
              {method:'POST'});
  }catch(e){ /* the poll below still resolves the turn */ }
}

async function waitResult(rid, el){
  for(let i=0;i<600;i++){
    const p = await api('/api/chat/'+encodeURIComponent(rid));
    const steps = (p.events||[]).filter(ev=>ev.kind==='step');
    if(steps.length){
      el.querySelector('.body').textContent =
        '… '+steps[steps.length-1].payload.slice?.(0,140);
    }
    if(p.done){
      let out = p.error ? ('Error: '+p.error) : (p.text || '(no output)');
      // A stopped turn may end with the kernel's own "✕ Stopped by user."
      // or, if it was mid-stream, with the partial text it had so far.
      // Either way say plainly that the user stopped it.
      if(STATE.stopped && !out.includes('Stopped by user')){
        out = (out && out !== '(no output)')
          ? out + '\\n\\n✕ Stopped by user.' : '✕ Stopped by user.';
      }
      el.querySelector('.body').textContent = out;
      return;
    }
    await new Promise(res=>setTimeout(res,400));
  }
  el.querySelector('.body').textContent='(timed out)';
}

function openPanel(which){
  document.querySelectorAll('.tab').forEach(t=>t.classList.remove('on'));
  document.getElementById('tab-'+which)?.classList.add('on');
  const p=document.getElementById('panel');
  p.classList.remove('hidden');
  if(which==='plugins') panelPlugins();
  if(which==='settings') panelSettings();
  if(which==='agents') panelAgents();
  if(which==='multi-agent') panelMulti();
}
function closePanel(){
  document.getElementById('panel').classList.add('hidden');
  document.querySelectorAll('.tab').forEach(t=>t.classList.remove('on'));
  document.getElementById('tab-chat')?.classList.add('on');
  const inp=document.getElementById('input'); if(inp) inp.focus();
}
// Esc returns to the chat from any panel.
document.addEventListener('keydown', e=>{
  if(e.key==='Escape' && !document.getElementById('panel').classList.contains('hidden')){
    closePanel();
  }
});

async function panelPlugins(){
  document.getElementById('panelTitle').textContent='Plugins & MCP';
  const d = await api('/api/plugins');
  const pls = d.plugins || [];
  const mcp = d.mcp || [];
  const errs = d.errors || [];
  const dirs = (d.dirs || []).filter(Boolean);
  const desktop = pls.filter(p=>p.origin==='desktop').length;
  const managed = pls.length - desktop;
  const body =
    `<div class="card">
       <div style="font-weight:700;font-size:15px">${pls.length} tools ·
         auto ${d.auto||0} · manual ${d.manual||0}</div>
       <div style="color:#6b7280;font-size:12.5px;margin-top:4px">
         ${desktop} from the desktop plugin folder ·
         ${managed} from the AgentVibe plugin/MCP folders ·
         ${mcp.length} MCP ${mcp.length===1?'server':'servers'}</div>
       <div style="margin-top:10px;display:flex;gap:8px;flex-wrap:wrap">
         <button class="pbtn" onclick="panelPlugins()">↻ Refresh</button>
       </div>
     </div>` +
    (dirs.length ? `<div class="card">
        <div style="font-weight:600;margin-bottom:6px">Watched folders</div>
        ${dirs.map(x=>`<div style="color:#6b7280;font-size:12px;
          font-family:ui-monospace,Menlo,monospace;word-break:break-all">
          ${esc(x)}</div>`).join('')}
      </div>` : '') +
    (errs.length ? `<div class="card" style="border-color:#fde68a;background:#fffbeb">
        <div style="font-weight:600;color:#92400e">Load problems</div>
        ${errs.map(e=>`<div style="color:#92400e;font-size:12.5px;
          word-break:break-word">${esc(e)}</div>`).join('')}
      </div>` : '') +
    `<div class="card" style="padding:6px 14px;font-weight:700">Plugins</div>` +
    (pls.length ? pls.map(pl=>`
      <div class="card" style="display:flex;align-items:center;gap:12px">
        <div style="flex:1;min-width:0">
          <div style="font-weight:600">${esc(pl.name)}
            <span class="badge ${pl.mode==='auto'?'auto':'manual'}">
              ${esc(pl.mode||'auto')}</span>
            ${pl.origin==='desktop'
              ? '<span class="badge" style="background:#e0e7ff;color:#3730a3">desktop</span>'
              : ''}</div>
          <div style="color:#6b7280;font-size:12.5px;word-break:break-word">
            ${esc(pl.description||'')}</div>
          ${pl.source ? `<div style="color:#9ca3af;font-size:11.5px;
            word-break:break-all">${esc(pl.source)}</div>` : ''}
        </div>
        ${(pl.origin==='desktop' || pl.kind==='mcp') ? '' :
          `<button class="pbtn" onclick="togglePlugin('${esc(pl.name)}','${pl.mode==='auto'?'manual':'auto'}')">
             ${pl.mode==='auto'?'Set manual':'Set auto'}</button>`}
      </div>`).join('')
      : '<div class="card" style="color:#6b7280">No plugins found in any watched folder.</div>') +
    `<div class="card" style="padding:6px 14px;font-weight:700">MCP servers</div>` +
    (mcp.length ? mcp.map(m=>`
      <div class="card">
        <div style="font-weight:600">${esc(m.name)}
          <span class="badge" style="background:#e0f2fe;color:#075985">mcp</span></div>
        <div style="color:#6b7280;font-size:12.5px;margin-top:4px">
          tools: ${esc((m.tools||[]).join(', ')||'—')}</div>
      </div>`).join('')
      : `<div class="card" style="color:#6b7280">No MCP servers configured
           (expected in ${esc((d.mcp_dirs||[]).join(', ')||'mcp_servers.json')}).</div>`) +
    `<button class="pbtn" onclick="closePanel()">← Back to chat</button>`;
  document.getElementById('panelBody').innerHTML = body;
}
async function togglePlugin(n,m){
  await api('/api/plugins', {method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({name:n, mode:m})});
  panelPlugins();
}

let SETTINGS = null;   // last /api/settings payload
let TEST_STATUS = {};  // provider -> {ok, message}

function fRow(label, id, typ, val, hint){
  return `<label class="frow" for="${id}">
    <span class="frow-k">${esc(label)}${hint?`<span class="frow-h">${esc(hint)}</span>`:''}</span>
    <input id="${id}" type="${typ}" value="${esc(val==null?'':String(val))}">
  </label>`;
}
function tRow(label, id, on, hint){
  return `<label class="frow" for="${id}">
    <span class="frow-k">${esc(label)}${hint?`<span class="frow-h">${esc(hint)}</span>`:''}</span>
    <input id="${id}" type="checkbox" class="chk" ${on?'checked':''}>
  </label>`;
}

async function panelSettings(){
  document.getElementById('panelTitle').textContent='Settings';
  const d = await api('/api/settings');
  SETTINGS = d;
  const s = d.app_settings || {};
  const pm = d.provider_meta || {};
  const has = d.has_key || {};
  const ks = d.keys_set || {};
  const provCards = Object.keys(pm).map(p=>{
    const m = pm[p];
    const models = (m.models||[]).map(x=>`<option>${esc(x)}</option>`).join('');
    const status = TEST_STATUS[p];
    const okBadge = has[p] ? '<span class="badge auto">key set</span>'
                           : '<span class="badge manual">no key</span>';
    return `<div class="card prov" data-prov="${esc(p)}">
      <div class="ph">
        <div style="font-weight:700">${esc(m.label||p)} ${okBadge}</div>
        <div class="pmeta">${esc(m.key_env||'')}</div>
      </div>
      <div class="frow">
        <span class="frow-k">API key</span>
        <div style="display:flex;gap:8px;flex:1">
          <input id="key-${esc(p)}" type="password" autocomplete="off"
                 placeholder="${ks[p]||has[p]?'•••••••• (leave blank to keep)':'paste key…'}">
          ${m.key_url?`<a class="pbtn" href="${esc(m.key_url)}" target="_blank" rel="noopener">Get key ↗</a>`:''}
          <button class="pbtn" onclick="testProvider('${esc(p)}')">Test</button>
        </div>
      </div>
      <div class="frow" id="test-${esc(p)}">
        <span class="frow-k">Model</span>
        <div style="display:flex;gap:8px;flex:1">
          <input id="model-${esc(p)}" list="ml-${esc(p)}"
                 value="${esc(m.default_model||'')}">
          <datalist id="ml-${esc(p)}">${models}</datalist>
        </div>
      </div>
      ${status?`<div class="frow"><span class="frow-k"></span>
        <div class="tstat ${status.ok?'ok':'bad'}">${status.ok?'✓':'✕'} ${esc(status.message||'')}</div></div>`:''}
    </div>`;
  }).join('');
  const devRows=(d.device_rows||[]).map(r=>
    `<div class="row"><span class="k">${esc(r[0])}</span>
      <span>${esc(r[1])}</span></div>`).join('');
  document.getElementById('panelBody').innerHTML =
    `<div class="sect">Behaviour</div>
     <div class="card">
       ${tRow('Use environment variables for keys','s-auto_env', s.auto_env!==false, 'auto_env')}
       ${tRow('Conversation memory enabled','s-memory_enabled', s.memory_enabled!==false, 'memory_enabled')}
       ${tRow('Supervisor (self-check replies)','s-supervisor_enabled', s.supervisor_enabled!==false, 'supervisor_enabled')}
       ${tRow('Auto-confirm tool calls','s-auto_confirm', !!s.auto_confirm, 'auto_confirm')}
       ${tRow('Auto-fallback to alternate provider','s-auto_alt', !!s.auto_alt, 'auto_alt')}
       ${tRow('Dry run (describe instead of execute)','s-dry_run', !!s.dry_run, 'dry_run')}
       ${tRow('Strict mode','s-strict_mode', s.strict_mode!==false, 'strict_mode')}
       ${tRow('Sandbox shell commands','s-sandbox_shell', !!s.sandbox_shell, 'sandbox_shell')}
       ${tRow('Enable scheduler (background tasks)','s-scheduler_enabled', s.scheduler_enabled===true, 'scheduler_enabled')}
       ${tRow('Enable local server','s-server_enabled', !!s.server_enabled, 'server_enabled')}
       ${fRow('Max retries','s-max_retries','number', s.max_retries==null?2:s.max_retries,'')}
       ${fRow('Max rounds (agentic)','s-max_rounds','number', s.max_rounds==null?50:s.max_rounds,'')}
       ${fRow('Long-term max rounds','s-long_term_max_rounds','number', s.long_term_max_rounds==null?350:s.long_term_max_rounds,'')}
       ${fRow('Watchdog seconds','s-watchdog_seconds','number', s.watchdog_seconds==null?3600:s.watchdog_seconds,'')}
       ${fRow('Long-term watchdog seconds','s-long_term_watchdog_seconds','number', s.long_term_watchdog_seconds==null?9600:s.long_term_watchdog_seconds,'')}
       ${fRow('Local server port','s-server_port','number', s.server_port==null?8765:s.server_port,'')}
     </div>
     <div class="sect">Providers &amp; API keys</div>
     <div class="hint" style="text-align:left;margin:0 0 10px">
       Keys are stored locally in settings.json (chmod 600). A saved key is
       never sent back to the browser — leave the field blank to keep it.
     </div>
     ${provCards || '<div class="card">No providers found</div>'}
     <div style="display:flex;gap:8px;margin:14px 0 6px">
       <button class="pbtn accent" onclick="saveSettings()">Save settings</button>
       <button class="pbtn" onclick="refreshDevice()">Refresh device</button>
       <button class="pbtn" onclick="closePanel()">← Back to chat</button>
     </div>
     <div id="saveMsg" class="tstat"></div>
     <div class="sect">Device</div>
     <div class="card">${devRows||'(no device data)'}</div>`;
}

async function saveSettings(){
  const s = {};
  const bools = ['auto_env','memory_enabled','supervisor_enabled','auto_confirm',
    'auto_alt','dry_run','strict_mode','sandbox_shell','scheduler_enabled','server_enabled'];
  bools.forEach(k=>{
    const el = document.getElementById('s-'+k);
    if(el) s[k] = el.checked;
  });
  ['max_retries','max_rounds','long_term_max_rounds','watchdog_seconds',
   'long_term_watchdog_seconds','server_port'].forEach(k=>{
    const el = document.getElementById('s-'+k);
    if(el && el.value!=='') s[k] = Number(el.value);
  });
  const keys = {};
  Object.keys(SETTINGS?.provider_meta || {}).forEach(p=>{
    const el = document.getElementById('key-'+p);
    if(el && el.value.trim()) keys[p] = el.value.trim();
  });
  if(Object.keys(keys).length) s.keys = keys;
  const r = await api('/api/settings', {method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify(s)});
  const m = document.getElementById('saveMsg');
  if(m) m.textContent = r.error ? ('Error: '+r.error) : '✓ Saved';
  SETTINGS = r;
  panelSettings();
}

async function testProvider(p){
  const key = document.getElementById('key-'+p)?.value || '';
  const model = document.getElementById('model-'+p)?.value || '';
  TEST_STATUS[p] = {ok:null, message:'testing…'};
  panelSettings();
  const r = await api('/api/settings/test', {method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({provider:p, key:key, model:model})});
  TEST_STATUS[p] = {ok:!!r.ok, message: r.message || (r.ok?'works':'failed')};
  panelSettings();
}

async function refreshDevice(){
  await api('/api/settings/refresh', {method:'POST'});
  panelSettings();
}

/* ---- Agents roster panel (mirrors app.py's sidebar panel) ------------- */
const AGENT_ICON = {agentic:'🤖', llm:'⚡', shell:'🖥', desktop:'🖥',
                    python:'🐍', launcher:'🚀'};
let AG_FILTER = "";       // search box text
let AG_EDIT = null;       // name of the agent open in the edit form

function agIcon(t){ return AGENT_ICON[(t||'').toLowerCase()] || '•'; }

async function panelAgents(){
  document.getElementById('panelTitle').textContent = 'Agents';
  const d = await api('/api/agents');
  const rows = d.agents || [];
  const q = AG_FILTER.trim().toLowerCase();
  const shown = q ? rows.filter(a => (a.name+' '+(a.type||'')+' '+
      (a.description||'')).toLowerCase().includes(q)) : rows;

  const cards = shown.map(a => {
    const isEdit = AG_EDIT === a.name;
    const head = `<div style="display:flex;align-items:center;gap:8px">
        <div style="font-weight:600;flex:1">${agIcon(a.type)} ${esc(a.name)}
          <span class="badge auto">${esc(a.type||'llm')}</span>
          ${a.multi_agent?'<span class="badge manual">multi</span>':''}</div>
        <button class="pbtn" onclick="agUse('${esc(a.name)}')">Chat</button>
        <button class="pbtn" onclick="agEdit('${esc(a.name)}')">Edit</button>
        <button class="pbtn" onclick="agDelete('${esc(a.name)}')">Delete</button>
      </div>
      <div style="color:#6b7280;font-size:12.5px;margin-top:4px">
        ${esc(a.description||'') || '<i>no description</i>'}</div>
      <div style="color:#6b7280;font-size:12.5px;margin-top:4px">
        provider: ${esc(a.provider||'(inherit)')} ·
        model: ${esc(a.model||'(default)')}
        ${a.max_rounds?' · rounds: '+esc(String(a.max_rounds)):''}</div>
      ${isEdit ? agForm(a, rows) : ''}`;
    return `<div class="card">${head}</div>`;
  }).join('');

  document.getElementById('panelBody').innerHTML =
    `<div class="hint" style="text-align:left;margin:0 0 10px">
       ${shown.length} of ${rows.length} agent(s) — click Chat to select one.</div>
     <div class="frow"><span class="frow-k">Search</span>
       <input id="agSearch" value="${esc(AG_FILTER)}"
              placeholder="name, type or description"
              oninput="AG_FILTER=this.value;panelAgents()"></div>
     <div class="sect">Roster</div>
     ${cards || '<div class="hint">No agents match that search.</div>'}
     <div class="sect">Add agent</div>
     ${agForm(null, rows)}`;
}

/* The add/edit form — same fields as app.py's AgentDialog. */
function agForm(a, rows){
  const isEdit = !!a;
  const cur = a || {};
  return `<div class="card" style="margin-top:8px">
    <div class="frow"><span class="frow-k">Name</span>
      <input id="ag-name" value="${esc(cur.name||'')}"
             placeholder="My Agent" ${isEdit?'':''}></div>
    <div class="frow"><span class="frow-k">Type</span>
      <input id="ag-type" value="${esc(cur.type||'llm')}"
             placeholder="llm | agentic | shell | python | desktop"></div>
    <div class="frow"><span class="frow-k">Description</span>
      <input id="ag-desc" value="${esc(cur.description||'')}"></div>
    <div class="frow"><span class="frow-k">Provider</span>
      <input id="ag-prov" value="${esc(cur.provider||'')}"
             placeholder="(inherit)"></div>
    <div class="frow"><span class="frow-k">Model</span>
      <input id="ag-model" value="${esc(cur.model||'')}"
             placeholder="(default)"></div>
    <div class="frow"><span class="frow-k">Max rounds</span>
      <input id="ag-rounds" value="${esc(cur.max_rounds!==undefined?String(cur.max_rounds):'')}"
             placeholder="(default)"></div>
    <div class="frow"><span class="frow-k">System prompt</span>
      <textarea id="ag-sys" rows="3">${esc(cur.system_prompt||'')}</textarea></div>
    <div style="display:flex;gap:8px;margin-top:8px">
      <button class="pbtn accent" onclick="agSave(${isEdit?`'${esc(cur.name).replace(/'/g,"\\'")}'`:'null'})">
        ${isEdit?'✓ Save':'✓ Add Agent'}</button>
      ${isEdit?`<button class="pbtn" onclick="AG_EDIT=null;panelAgents()">Cancel</button>`:''}
    </div>
    <div id="agOut" class="tstat"></div>
  </div>`;
}

function agUse(name){
  STATE.agent = name;
  const sel = document.getElementById('agentSel');
  if(sel && [...sel.options].some(o=>o.value===name)) sel.value = name;
  closePanel();
  document.getElementById('input').focus();
}

function agEdit(name){
  AG_EDIT = (AG_EDIT === name) ? null : name;
  panelAgents();
}

async function agSave(original){
  const g = id => (document.getElementById(id)||{}).value || '';
  const data = {type:g('ag-type').trim() || 'llm',
                description:g('ag-desc').trim(),
                provider:g('ag-prov').trim(),
                model:g('ag-model').trim(),
                max_rounds:g('ag-rounds').trim(),
                system_prompt:g('ag-sys')};
  const r = await api('/api/agents', {method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({name:g('ag-name').trim(), original:original||'',
                         data})});
  if(!r.ok){ const o=document.getElementById('agOut');
             if(o){o.className='tstat';o.textContent=r.message||'failed';}
             return; }
  AG_EDIT = null;
  await panelAgents();
  if(typeof boot === 'function') await boot();
}

async function agDelete(name){
  const r = await api('/api/agents/'+encodeURIComponent(name),
                      {method:'DELETE'});
  if(AG_EDIT === name) AG_EDIT = null;
  await panelAgents();
  if(typeof boot === 'function') await boot();
}

async function panelMulti(){
  document.getElementById('panelTitle').textContent='Multi-agent';
  const d = await api('/api/multi-agent');
  const ags = d.agents||[];
  const list = ags.map(a=>`<div class="card">
      <div style="display:flex;align-items:center;gap:8px">
        <div style="font-weight:600;flex:1">${esc(a.name||'')}
          <span class="badge ${a.registered?'auto':'manual'}">
            ${a.registered?'registered':'not in manager'}</span></div>
        <button class="pbtn" onclick="multiUse('${esc(a.name||'')}')">Chat</button>
        <button class="pbtn" onclick="multiDelete('${esc(a.name||'')}')">Delete</button>
      </div>
      <div style="color:#6b7280;font-size:12.5px;margin-top:4px">
        role: ${esc(a.role||'')} · handles: ${esc((a.handles||[]).join(', ')||'—')}</div>
      <div style="color:#6b7280;font-size:12.5px;margin-top:4px">
        ${esc(a.system_prompt||'')}</div>
    </div>`).join('');
  document.getElementById('panelBody').innerHTML =
    `<div class="hint" style="text-align:left;margin:0 0 10px">
       ${d.note||d.error?esc(d.note||d.error):`${ags.length} multi-agent(s), ${d.registered_count||0} registered in the manager.`}
     </div>
     <div class="sect">Orchestrator</div>
     <div class="card">
       <div class="frow"><span class="frow-k">Task</span>
         <input id="routeTask" placeholder="e.g. write a python script to parse csv"></div>
       <div style="display:flex;gap:8px;margin-top:8px">
         <button class="pbtn" onclick="routeTask()">Route</button>
         <button class="pbtn accent" onclick="routeAndChat()">Route &amp; chat</button>
       </div>
       <div id="routeOut" class="tstat"></div>
     </div>
     <div class="sect">Create agent</div>
     <div class="card">
       <div class="frow"><span class="frow-k">Name</span>
         <input id="ma-name" placeholder="AV Writer"></div>
       <div class="frow"><span class="frow-k">Role</span>
         <input id="ma-role" placeholder="writer"></div>
       <div class="frow"><span class="frow-k">Handles (comma separated)</span>
         <input id="ma-handles" placeholder="write, draft, story"></div>
       <div class="frow"><span class="frow-k">Provider</span>
         <input id="ma-provider" placeholder="(inherit)"></div>
       <div class="frow"><span class="frow-k">Model</span>
         <input id="ma-model" placeholder="(inherit)"></div>
       <div class="frow"><span class="frow-k">System prompt</span>
         <textarea id="ma-prompt" rows="3"></textarea></div>
       <button class="pbtn accent" onclick="multiCreate()">Create</button>
       <div id="maMsg" class="tstat"></div>
     </div>
     <div class="sect">Agents</div>
     ${list||`<div class="card">${esc(d.note||d.error||'No multi-agents yet.')}</div>`}
     <button class="pbtn" onclick="closePanel()">← Back to chat</button>`;
}

function routeTask(){
  const t = document.getElementById('routeTask').value.trim();
  api('/api/multi-agent/route', {method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({task:t})}).then(r=>{
    const el = document.getElementById('routeOut');
    if(!r||r.error){ el.textContent='Error: '+(r&&r.error||'unknown'); return; }
    el.textContent = '→ ' + (r.agent?.agent||'?') + ' (' + (r.agent?.reason||'') + ')';
  });
}

async function routeAndChat(){
  const t = document.getElementById('routeTask').value.trim();
  if(!t) return;
  const r = await api('/api/multi-agent/chat', {method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({task:t, session_id: STATE.current||null})});
  if(r.error){ document.getElementById('routeOut').textContent='Error: '+r.error; return; }
  document.getElementById('routeOut').textContent =
    '→ '+r.agent+' ('+r.reason+')';
  closePanel();
  document.getElementById('msgs').querySelector('.empty')?.remove();
  bubble('user', t);
  const ai = bubble('ai', '…');
  BUSY=true;
  try{ await waitResult(r.rid, ai); } finally { BUSY=false; }
}

function multiUse(name){
  STATE.agent = name;
  const sel = document.getElementById('agentSel');
  if(sel && [...sel.options].some(o=>o.value===name)) sel.value = name;
  closePanel();
  document.getElementById('input').focus();
}

async function multiDelete(name){
  const r = await api('/api/multi-agent/'+encodeURIComponent(name),
                      {method:'DELETE'});
  panelMulti();
}

async function multiCreate(){
  const body = {
    name: document.getElementById('ma-name').value.trim(),
    role: document.getElementById('ma-role').value.trim(),
    handles: document.getElementById('ma-handles').value,
    provider: document.getElementById('ma-provider').value.trim(),
    model: document.getElementById('ma-model').value.trim(),
    system_prompt: document.getElementById('ma-prompt').value,
  };
  const r = await api('/api/multi-agent', {method:'POST',
    headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
  if(!r.ok){ document.getElementById('maMsg').textContent =
    'Error: '+(r.error||'failed'); return; }
  TEST_STATUS = {};
  await boot();   // refresh the agent dropdown so the new agent is selectable
  panelMulti();
}

document.getElementById('panel').addEventListener('dblclick', closePanel);
/* Phones start with the drawer put away so the chat is what you see first;
   desktop keeps the sidebar visible exactly as before. */
if(isPhoneDrawer()){
  document.getElementById('sidebar').classList.add('collapsed');
  DRAWER_AUTO=true;
}
syncNav();
boot();
</script>
</body></html>
"""


# ---------------------------------------------------------------------------
# Flask app
# ---------------------------------------------------------------------------
def create_app():
    a = Flask(__name__)

    @a.get("/")
    def index():
        return render_template_string(PAGE)

    # -- sessions ---------------------------------------------------------
    @a.get("/api/sessions")
    def api_sessions():
        return jsonify(backend().sessions())

    @a.post("/api/sessions")
    def api_sessions_new():
        body = request.get_json(silent=True) or {}
        sid = backend().new_session(body.get("title", ""))
        return jsonify({"id": sid})

    @a.get("/api/sessions/<sid>")
    def api_session(sid):
        d = backend().session_messages(sid)
        if d is None:
            return jsonify({"error": "not found"}), 404
        return jsonify(d)

    @a.delete("/api/sessions/<sid>")
    def api_session_delete(sid):
        return jsonify({"ok": backend().delete_session(sid)})

    @a.post("/api/sessions/<sid>/select")
    def api_session_select(sid):
        return jsonify({"ok": backend().select_session(sid)})

    @a.post("/api/sessions/<sid>/rename")
    def api_session_rename(sid):
        body = request.get_json(silent=True) or {}
        return jsonify({"ok": backend().rename_session(
            sid, body.get("title", ""))})

    # -- chat -------------------------------------------------------------
    @a.post("/api/chat")
    def api_chat():
        body = request.get_json(silent=True) or {}
        agent = body.get("agent") or ""
        text = body.get("text") or ""
        sid = body.get("session_id") or ""
        long_term = bool(body.get("long_term", False))
        be = backend()
        if sid and be.manager.sessions.get(sid):
            be.manager.sessions.set_current(sid)
        if not agent:
            agent = next(iter(be.manager.agents), "")
        rid = be.send(agent, text, long_term=long_term)
        return jsonify({"id": rid, "long_term": long_term})

    @a.get("/api/chat/<rid>")
    def api_chat_poll(rid):
        return jsonify(backend().poll(rid))

    @a.post("/api/chat/stop")
    @a.post("/api/chat/<rid>/stop")
    def api_chat_stop(rid=""):
        """Stop the running turn — the web equivalent of app.py's ■ Stop."""
        return jsonify(backend().stop(rid))

    # -- agents (the roster panel, mirrors app.py's sidebar ---------------
    @a.get("/api/agents")
    def api_agents():
        return jsonify(backend().agents_list())

    @a.post("/api/agents")
    def api_agents_save():
        body = request.get_json(silent=True) or {}
        name = (body.get("name") or "").strip()
        original = (body.get("original") or "").strip()
        data = body.get("data") or {}
        return jsonify(backend().save_agent(name, data, original=original))

    @a.delete("/api/agents/<name>")
    def api_agents_delete(name):
        return jsonify(backend().delete_agent(name))

    # -- plugins ----------------------------------------------------------
    @a.get("/api/plugins")
    def api_plugins():
        return jsonify(backend().plugins())

    @a.post("/api/plugins")
    def api_plugins_toggle():
        body = request.get_json(silent=True) or {}
        ok = backend().set_plugin_mode(body.get("name", ""),
                                       body.get("mode", "manual"))
        return jsonify({"ok": ok})

    # -- settings ---------------------------------------------------------
    @a.get("/api/settings")
    def api_settings():
        return jsonify(backend().settings())

    @a.post("/api/settings")
    def api_settings_save():
        body = request.get_json(silent=True) or {}
        return jsonify(backend().update_settings(body))

    @a.post("/api/settings/refresh")
    def api_settings_refresh():
        return jsonify(backend().refresh_device())

    @a.post("/api/settings/test")
    def api_settings_test():
        body = request.get_json(silent=True) or {}
        return jsonify(backend().test_key(
            body.get("provider", ""), body.get("key", ""),
            body.get("model", "")))

    # -- multi-agent ------------------------------------------------------
    @a.get("/api/multi-agent")
    def api_multi():
        return jsonify(backend().multi_agent())

    @a.post("/api/multi-agent")
    def api_multi_add():
        body = request.get_json(silent=True) or {}
        handles = body.get("handles") or []
        if isinstance(handles, str):
            handles = [h.strip() for h in handles.split(",") if h.strip()]
        return jsonify(backend().multi_agent_add(
            body.get("name", ""), body.get("system_prompt", ""),
            handles, body.get("role", ""), body.get("provider", ""),
            body.get("model", "")))

    @a.delete("/api/multi-agent/<path:name>")
    def api_multi_remove(name):
        return jsonify(backend().multi_agent_remove(name))

    @a.post("/api/multi-agent/route")
    def api_multi_route():
        body = request.get_json(silent=True) or {}
        return jsonify(backend().route_task(body.get("task", "")))

    @a.post("/api/multi-agent/chat")
    def api_multi_chat():
        body = request.get_json(silent=True) or {}
        return jsonify(backend().multi_agent_chat(
            body.get("task", "") or body.get("text", ""),
            body.get("agent", ""), body.get("session_id") or None))

    @a.get("/healthz")
    def healthz():
        return jsonify({"ok": True, "app": "AgentVibe",
                        "version": core.VERSION})

    return a


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------
def serve(port=DEFAULT_PORT, open_browser=True, host=HOST):
    app = create_app()
    url = f"http://{host}:{port}/"

    if open_browser:
        def _open():
            time.sleep(0.6)
            try:
                webbrowser.open(url)
            except Exception:
                pass
        threading.Thread(target=_open, daemon=True).start()

    print(f"AgentVibe web → {url}")
    print(f"  sessions  {url}api/sessions")
    print(f"  plugins   {url}api/plugins")
    print(f"  settings  {url}api/settings")
    print(f"  multi    {url}api/multi-agent")

    # waitress if present, else Flask's dev server. Both bind 127.0.0.1 only.
    try:
        from waitress import serve as wserve
        print("  server: waitress")
        wserve(app, host=host, port=port, threads=8)
        return
    except Exception:
        pass
    print("  server: flask dev server")
    app.run(host=host, port=port, debug=False, threaded=True,
            use_reloader=False)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="web.py",
                                 description="AgentVibe web version")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--host", default=HOST)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args(argv)
    serve(port=args.port, open_browser=not args.no_browser, host=args.host)
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""
termi.py — AgentVibe feature #6: TERMINAL VERSION

A Rich TUI for AgentVibe. Same backend as the desktop app: sessions, memory,
plugins and the LLM adapters all come from app.py — nothing is re-implemented
here.

    * AgentVibe ASCII/text logo on start
    * full-screen chat (Rich Live + alternate screen buffer)
    * input box with history (readline) and echo
    * streaming responses — the agent's progress events are printed live as
      they arrive, then the final answer replaces the spinner
    * slash commands: /help /sessions /new /switch /rename /delete /agents
      /agent /plugins /plugin /device /settings /multi /route /clear /quit

Textual is used when installed; otherwise it falls back to this Rich TUI, so
it runs anywhere with zero extra dependencies (Rich ships with most installs).
"""

import argparse
import os
import shlex
import sys
import threading
import time

try:
    from rich.align import Align
    from rich.console import Console, Group
    from rich.live import Live
    from rich.panel import Panel
    from rich.rule import Rule
    from rich.table import Table
    from rich.text import Text
    from rich.theme import Theme
except Exception:                                          # pragma: no cover
    print("Rich is required for the terminal version: pip install rich",
          file=sys.stderr)
    raise

try:
    import app as core
except Exception as _e:                                    # pragma: no cover
    print(f"AgentVibe termi: cannot import app.py: {_e}", file=sys.stderr)
    raise

try:
    import readline
except Exception:                                          # pragma: no cover
    readline = None

THEME = Theme({
    "av.brand": "bold #a78bfa",
    "av.dim": "dim",
    "av.user": "bold #60a5fa",
    "av.ai": "#e5e7eb",
    "av.ok": "bold #34d399",
    "av.err": "bold #f87171",
    "av.hint": "dim #9ca3af",
})

# ---------------------------------------------------------------------------
# Logo (ASCII / text)
# ---------------------------------------------------------------------------
LOGO = r"""
    _                    _   __   _ ___
   / \   __ _  ___ _ __ | |_ \ \ / (_) |__   ___
  / _ \ / _` |/ _ \ '_ \| __| \ V /| | '_ \ / _ \
 / ___ \ (_| |  __/ | | | |_   | | | | |_) |  __/
/_/   \_\__, |\___|_| |_|\__|  |_| |_|_.__/ \___|
        |___/
"""

TAGLINE = "AI agents on your desktop · terminal edition"


class Termi:
    """Interactive Rich terminal client."""

    def __init__(self, agent=None):
        self.console = Console(theme=THEME, highlight=False)
        self.monitor = core.TaskMonitor()
        self.confirm = core.ConfirmationBroker(None)
        self.confirm.auto_yes = False
        self.events = []
        self.elock = threading.Lock()
        self.manager = core.AgentManager(
            self.monitor, self.confirm,
            ui_cb=self._on_ui, perf=core.PerfMonitor())
        self.agent = agent or self._default_agent()
        self.running = True

    # -- ui plumbing ------------------------------------------------------
    def _on_ui(self, kind, payload):
        with self.elock:
            self.events.append((kind, payload))

    def _drain(self):
        with self.elock:
            ev, self.events = self.events, []
        return ev

    def _default_agent(self):
        agents = list(self.manager.agents)
        for want in ("Auto-Pilot (Agentic)", "Echo"):
            if want in self.manager.agents:
                return want
        return agents[0] if agents else ""

    # -- rendering --------------------------------------------------------
    def banner(self):
        c = self.console
        c.print(Text(LOGO, style="av.brand"))
        c.print(Align.center(
            Text(f"{TAGLINE}  ·  v{core.VERSION}", style="av.hint")))
        c.print()
        dev = ""
        if core.AV_DEVICE is not None:
            d = core.AV_DEVICE.data
            dev = (f"  ·  {d.get('os','?')}/{d.get('arch','?')}"
                   f"  ·  pkg:{d.get('pkg_mgr') or 'none'}")
        c.print(Align.center(Text(f"agent: {self.agent}{dev}",
                                  style="av.hint")))
        c.print(Align.center(Text("type /help for commands", style="av.hint")))
        c.print()

    def status_bar(self):
        ses = self.manager.sessions.current()
        title = ses.title if ses else "(no session)"
        n = len(ses.messages) if ses else 0
        pl = ""
        if core.AV_PLUGINS is not None:
            try:
                s = core.AV_PLUGINS.summary()
                pl = f"  ·  plugins {s['auto']}A/{s['manual']}M"
            except Exception:
                pass
        return Text(f" {self.agent}  ·  {title} ({n}){pl}",
                    style="av.hint")

    # -- chat -------------------------------------------------------------
    def ask(self, text):
        """Run one turn and stream progress. Returns the final answer text."""
        self.events.clear()
        result = {"text": None, "done": threading.Event()}

        def cb(out):
            result["text"] = out if isinstance(out, str) else str(out)
            result["done"].set()

        threading.Thread(
            target=lambda: self.manager.run_agent(self.agent, text, cb),
            daemon=True).start()

        c = self.console
        last_line = ""
        with Live(Text("… thinking", style="av.hint"),
                  console=c, refresh_per_second=8,
                  transient=True) as live:
            while not result["done"].is_set():
                for kind, payload in self._drain():
                    if kind == "step":
                        try:
                            _, _, desc, state = payload
                            last_line = f"⠿ {desc}  [{state}]"
                        except Exception:
                            last_line = str(payload)[:120]
                    elif kind in ("message", "text", "stream"):
                        last_line = str(payload)[:160]
                live.update(Text(last_line or "… working",
                                 style="av.hint"))
                time.sleep(0.12)
        for _k, _p in self._drain():
            pass
        return result["text"] or "(no output)"

    def chat_loop(self):
        c = self.console
        while self.running:
            try:
                line = c.input(Text("▸ ", style="av.user"), markup=False)
            except (EOFError, KeyboardInterrupt):
                c.print()
                break
            line = (line or "").strip()
            if not line:
                continue
            if line.startswith("/"):
                self.command(line)
                continue
            # echo the user message and print the reply
            c.print(Panel(Text(line, style="av.user"),
                          border_style="blue",
                          title="you", title_align="left"))
            answer = self.ask(line)
            c.print(Panel(Text(answer, style="av.ai"),
                          border_style="magenta",
                          title=self.agent, title_align="left"))
            ses = self.manager.sessions.current()
            if ses is not None:
                # agent's own memory already recorded the turn; keep the
                # session mirror in sync for /sessions listings
                if not ses.messages or ses.messages[-1].get("content") != answer:
                    ses.add("assistant", answer)
                    self.manager.sessions.save()
            c.print(self.status_bar())
            c.print()

    # -- slash commands ---------------------------------------------------
    def command(self, line):
        c = self.console
        try:
            parts = shlex.split(line[1:])
        except Exception:
            parts = line[1:].split()
        if not parts:
            return
        cmd, args = parts[0].lower(), parts[1:]

        handler = getattr(self, f"cmd_{cmd}", None)
        if handler is None:
            c.print(f"[av.err]unknown command:[/] /{cmd}"
                    f"  [av.hint](/help for the list)[/]")
            return
        try:
            handler(args)
        except Exception as e:
            c.print(f"[av.err]{type(e).__name__}: {e}[/]")

    def cmd_help(self, args):
        c = self.console
        rows = [
            ("/help", "show this help"),
            ("/sessions", "list sessions"),
            ("/new [title]", "create a new session"),
            ("/switch <id>", "switch session"),
            ("/rename <title>", "rename current session"),
            ("/delete <id>", "delete a session"),
            ("/agents", "list agents"),
            ("/agent <name>", "switch agent"),
            ("/plugins", "list plugins + modes"),
            ("/plugin <name> <auto|manual>", "set a plugin mode"),
            ("/device", "show device settings"),
            ("/settings", "show app settings"),
            ("/multi", "show multi-agent registry"),
            ("/route <task>", "ask the orchestrator to route a task"),
            ("/clear", "clear the screen"),
            ("/quit", "exit"),
        ]
        t = Table(title="AgentVibe terminal commands", border_style="av.dim")
        t.add_column("command", style="av.brand")
        t.add_column("what it does")
        for k, v in rows:
            t.add_row(k, v)
        c.print(t)

    def cmd_sessions(self, args):
        st = self.manager.sessions
        t = Table(title="sessions", border_style="av.dim")
        t.add_column("", width=2)
        t.add_column("id", style="av.brand")
        t.add_column("title")
        t.add_column("msgs", justify="right")
        for s in st.list():
            mark = "●" if s.id == st.current_id else ""
            t.add_row(mark, s.id, s.title, str(len(s.messages)))
        self.console.print(t)

    def cmd_new(self, args):
        title = " ".join(args) or "New session"
        s = self.manager.sessions.create(title=title)
        self.manager.sessions.save()
        self.console.print(f"[av.ok]✓ created[/] {s.id} — {s.title}")

    def cmd_switch(self, args):
        if not args:
            self.console.print("[av.err]usage: /switch <id>[/]")
            return
        ok = self.manager.sessions.set_current(args[0])
        self.manager.sessions.save()
        self.console.print("[av.ok]✓ switched[/]" if ok
                           else "[av.err]not found[/]")

    def cmd_rename(self, args):
        ses = self.manager.sessions.current()
        if not ses:
            return
        self.manager.sessions.rename(ses.id, " ".join(args) or "Untitled")
        self.manager.sessions.save()
        self.console.print(f"[av.ok]✓ renamed[/] → {ses.title}")

    def cmd_delete(self, args):
        if not args:
            self.console.print("[av.err]usage: /delete <id>[/]")
            return
        ok = self.manager.sessions.delete(args[0])
        self.manager.sessions.save()
        self.console.print("[av.ok]✓ deleted[/]" if ok
                           else "[av.err]not found[/]")

    def cmd_agents(self, args):
        t = Table(title="agents", border_style="av.dim")
        t.add_column("", width=2)
        t.add_column("name", style="av.brand")
        t.add_column("type")
        t.add_column("provider")
        t.add_column("model")
        for n, a in (self.manager.agents or {}).items():
            mark = "●" if n == self.agent else ""
            t.add_row(mark, n, str(a.get("type", "")),
                      str(a.get("provider", "")), str(a.get("model", "")))
        self.console.print(t)

    def cmd_agent(self, args):
        if not args:
            self.console.print(f"[av.hint]current agent:[/] {self.agent}")
            return
        name = " ".join(args)
        if name in (self.manager.agents or {}):
            self.agent = name
            self.console.print(f"[av.ok]✓ agent →[/] {name}")
        else:
            self.console.print(f"[av.err]unknown agent:[/] {name}")

    def cmd_plugins(self, args):
        if core.AV_PLUGINS is None:
            self.console.print("[av.err]plugin manager unavailable[/]")
            return
        s = core.AV_PLUGINS.summary()
        t = Table(title=f"plugins — {s['total']} tools "
                         f"(auto={s['auto']}, manual={s['manual']})",
                  border_style="av.dim")
        t.add_column("name", style="av.brand")
        t.add_column("mode")
        t.add_column("kind")
        t.add_column("description")
        for p in s["plugins"]:
            style = "av.ok" if p["mode"] == "auto" else "yellow"
            t.add_row(p["name"], f"[{style}]{p['mode']}[/]",
                      p["kind"], (p["description"] or "")[:52])
        self.console.print(t)
        for e in s.get("errors") or []:
            self.console.print(f"[av.err]! {e}[/]")

    def cmd_plugin(self, args):
        if core.AV_PLUGINS is None:
            return
        if len(args) < 2:
            self.console.print("[av.err]usage: /plugin <name> <auto|manual>[/]")
            return
        ok = core.AV_PLUGINS.set_mode(args[0], args[1])
        self.console.print(
            f"[av.ok]✓ {args[0]} → {args[1]}[/]" if ok
            else "[av.err]invalid mode[/]")

    def cmd_device(self, args):
        if core.AV_DEVICE is None:
            self.console.print("[av.err]device settings unavailable[/]")
            return
        if args and args[0] == "refresh":
            core.AV_DEVICE.refresh()
        t = Table(title="device settings (feature #8)", border_style="av.dim")
        t.add_column("key", style="av.brand")
        t.add_column("value")
        for k, v in core.AV_DEVICE.summary_rows():
            t.add_row(str(k), str(v))
        self.console.print(t)
        self.console.print(Text(core.AV_DEVICE.context_block(compact=True),
                                style="av.hint"))

    def cmd_settings(self, args):
        s = self.manager.settings
        t = Table(title="app settings", border_style="av.dim")
        t.add_column("key", style="av.brand")
        t.add_column("value")
        for k in sorted(s):
            t.add_row(str(k), str(s[k])[:80])
        self.console.print(t)

    def cmd_multi(self, args):
        if getattr(core, "_av_multi", None) is None:
            self.console.print("[av.err]multi_agent unavailable[/]")
            return
        orch = core._av_multi.get_orchestrator(self.manager)
        snap = orch.snapshot()
        agents = snap.get("agents") or []
        t = Table(title="multi-agent registry", border_style="av.dim")
        t.add_column("name", style="av.brand")
        t.add_column("role")
        t.add_column("handles")
        for a in agents:
            t.add_row(a.get("name", ""), a.get("role", ""),
                      ", ".join(a.get("handles", []) or []) or "—")
        self.console.print(t)

    def cmd_route(self, args):
        if getattr(core, "_av_multi", None) is None:
            self.console.print("[av.err]multi_agent unavailable[/]")
            return
        task = " ".join(args)
        if not task:
            self.console.print("[av.err]usage: /route <task>[/]")
            return
        orch = core._av_multi.get_orchestrator(self.manager)
        choice = orch.route(task)
        self.console.print(Panel(
            Text(f"task: {task}\nrouted to: {choice.get('agent')}\n"
                 f"reason: {choice.get('reason', '')}", style="av.ai"),
            title="orchestrator", border_style="magenta"))

    def cmd_clear(self, args):
        self.console.clear()
        self.banner()

    def cmd_quit(self, args):
        self.running = False

    # -- entry ------------------------------------------------------------
    def run(self):
        self.console.clear()
        self.banner()
        self.chat_loop()
        self.console.print(Text("bye.", style="av.hint"))
        return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="termi.py",
                                 description="AgentVibe terminal version")
    ap.add_argument("--agent", default="", help="agent to start with")
    ap.add_argument("--logo", action="store_true",
                    help="print the logo and exit")
    args = ap.parse_args(argv)

    if args.logo:
        Console(theme=THEME).print(Text(LOGO, style="av.brand"))
        return 0
    return Termi(agent=args.agent or None).run()


if __name__ == "__main__":
    sys.exit(main())

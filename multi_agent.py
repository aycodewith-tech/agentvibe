#!/usr/bin/env python3
"""
multi_agent.py — AgentVibe feature #7: MULTI-AGENT MODE

Users create multiple agents, each with its own system prompt, function
affinity and ConversationMemory namespace. An orchestrator routes an incoming
task to the best-suited agent.

Integration
-----------
* Agents are REGISTERED into the running `app.AgentManager.agents` dict, so
  the existing run path (`run_agent(name, ...)`) drives them unchanged.
* Each agent's memory is namespaced: ConversationMemory(..., namespace=
  "multi:<agent>"), so histories never bleed between agents.
* Works with the existing scheduler: a schedule stores an `agent` name; the
  orchestrator can pre-route an unscheduled task, and `SchedulerAdapter`
  routes "auto" schedules at fire time. `bind_scheduler()` shows how.

Registry persists to ~/.agentvibe/multi_agents.json.

CLI:
    python3 multi_agent.py list
    python3 multi_agent.py create --name Researcher --prompt "..." --handles research,search
    python3 multi_agent.py route "latest news on X"
    python3 multi_agent.py remove Researcher
"""

import json
import os
import re
import sys
from datetime import datetime

AGENTVIBE_DIR = os.path.expanduser("~/.agentvibe")
REGISTRY_FILE = os.path.join(AGENTVIBE_DIR, "multi_agents.json")

# ---------------------------------------------------------------------------
# Default roster — a small set that between them cover the common intents.
# Users can add/remove freely; these mirror the app's built-in agent types.
# ---------------------------------------------------------------------------
DEFAULT_ROSTER = [
    {
        "name": "AV Orchestrator",
        "role": "planner",
        "system_prompt": (
            "You are the AgentVibe orchestrator. Break the user's request "
            "into concrete steps, pick the right specialist for each, and "
            "report the combined result. Be concise."),
        "handles": ["plan", "planning", "orchestrate", "coordinate", "task"],
        "provider": "", "model": "",
    },
    {
        "name": "AV Coder",
        "role": "engineer",
        "system_prompt": (
            "You are an expert software engineer. Write, read and debug "
            "code. Prefer small, correct patches and explain the fix."),
        "handles": ["code", "python", "bug", "error", "function", "script",
                    "refactor", "debug"],
        "provider": "", "model": "",
    },
    {
        "name": "AV Researcher",
        "role": "researcher",
        "system_prompt": (
            "You are a web researcher. Search, read and summarise sources "
            "accurately. Always cite what you relied on."),
        "handles": ["research", "search", "news", "find", "article",
                    "source", "look up"],
        "provider": "", "model": "",
    },
    {
        "name": "AV Shell",
        "role": "operator",
        "system_prompt": (
            "You are a shell operator. Run commands, inspect the system and "
            "report results. Prefer the device's own tools."),
        "handles": ["shell", "command", "terminal", "file", "folder",
                    "directory", "disk", "process"],
        "provider": "", "model": "",
    },
]


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _app_module():
    """Return the imported `app` module, or None if it is not loaded."""
    return sys.modules.get("app")


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------
class AgentRegistry:
    """Loads/saves the multi-agent roster from multi_agents.json."""

    def __init__(self, path=REGISTRY_FILE):
        self.path = path
        self.agents = {}
        self.load()

    def load(self):
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    self.agents = data
                    return self.agents
            except Exception:
                pass
        # seed with defaults
        self.agents = {a["name"]: dict(a) for a in DEFAULT_ROSTER}
        self.save()
        return self.agents

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.agents, f, indent=2, sort_keys=True)
            os.replace(tmp, self.path)
        except Exception:
            pass
        return self.agents

    def add(self, name, system_prompt="", handles=None, role="",
            provider="", model=""):
        name = (name or "").strip()
        if not name:
            raise ValueError("agent name required")
        self.agents[name] = {
            "name": name,
            "role": role or "custom",
            "system_prompt": system_prompt or "",
            "handles": list(handles or []),
            "provider": provider or "",
            "model": model or "",
            "created": _now(),
        }
        self.save()
        return self.agents[name]

    def remove(self, name):
        if name in self.agents:
            self.agents.pop(name)
            self.save()
            return True
        return False

    def get(self, name):
        return self.agents.get(name)

    def list(self):
        return [self.agents[k] for k in sorted(self.agents)]


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------
class Orchestrator:
    """Routes a task to the best agent, using keyword/handle affinity.

    Scoring is deliberately simple and deterministic (no LLM required, so
    routing works offline and costs nothing):

        +3  an explicit handle matches the task text
        +2  the agent's name appears in the task
        +1  a word from the agent's role matches
    Ties break by roster order, so the roster's first entry wins.
    """

    def __init__(self, registry, manager=None):
        self.registry = registry
        self.manager = manager

    # -- routing ----------------------------------------------------------
    def score(self, task, agent):
        t = (task or "").lower()
        words = set(re.findall(r"[a-z0-9_]+", t))
        s = 0
        hits = []
        for h in (agent.get("handles") or []):
            hl = str(h).lower()
            if hl and (hl in t or hl in words):
                s += 3
                hits.append(hl)
        nm = (agent.get("name") or "").lower()
        if nm and nm in t:
            s += 2
            hits.append(nm)
        role = (agent.get("role") or "").lower()
        if role and role in words:
            s += 1
            hits.append(role)
        return s, hits

    def route(self, task):
        """Return {'agent', 'reason', 'score', 'candidates'} for `task`."""
        best, best_score, best_hits = None, -1, []
        candidates = []
        for a in self.registry.list():
            sc, hits = self.score(task, a)
            candidates.append({"agent": a["name"], "score": sc,
                               "hits": hits})
            if sc > best_score:
                best, best_score, best_hits = a, sc, hits
        if best is None:
            return {"agent": "", "score": 0,
                    "reason": "no agents registered", "candidates": []}
        if best_score <= 0:
            # nothing matched — fall back to the orchestrator/planner agent
            for a in self.registry.list():
                if a.get("role") in ("planner", "orchestrator"):
                    best, best_hits, best_score = a, ["fallback"], 0
                    break
            reason = "no keyword match — routed to the orchestrator"
        else:
            reason = "matched: " + ", ".join(sorted(set(best_hits)))
        return {"agent": best["name"], "score": best_score,
                "reason": reason, "candidates": candidates}

    # -- manager bridge ---------------------------------------------------
    def sync_to_manager(self, manager=None):
        """Register every roster agent into manager.agents.

        Adds the *name* if missing; never overwrites an agent the user has
        already configured by hand. Returns the number added.

        A roster agent without an explicit provider/model inherits them from
        an already-configured LLM agent in the manager, so a freshly created
        multi-agent is immediately runnable instead of failing with
        "No API key for ''".
        """
        mgr = manager or self.manager
        if mgr is None:
            return 0
        # Find a donor agent that already has provider+model configured.
        # Prefer one whose model is actually offered by its provider — the
        # app ships a few presets pointing at unknown models, and inheriting
        # one of those would make the new agent fail on its first call.
        donor_p = donor_m = ""
        valid_p = valid_m = ""
        known = getattr(_app_module(), "PROVIDER_META", {}) or {}
        for _n, _a in (mgr.agents or {}).items():
            _p, _m = _a.get("provider"), _a.get("model")
            if not (_p and _m) or _a.get("type") not in ("llm", "agentic"):
                continue
            if not donor_p:
                donor_p, donor_m = _p, _m
            models = (known.get(_p) or {}).get("models") or []
            if _m in models:
                valid_p, valid_m = _p, _m
                break
        if valid_p:
            donor_p, donor_m = valid_p, valid_m
        added = 0
        for a in self.registry.list():
            if a["name"] in mgr.agents:
                continue
            provider = a.get("provider") or donor_p
            model = a.get("model") or donor_m
            mgr.agents[a["name"]] = {
                "name": a["name"],
                "type": "agentic" if provider else "llm",
                "provider": provider,
                "model": model,
                "system_prompt": a.get("system_prompt") or "",
                "multi_agent": True,
                "role": a.get("role", "custom"),
            }
            added += 1
        return added

    def memory(self, agent_name):
        """Return the namespaced ConversationMemory for an agent."""
        try:
            import memory as _mem
            return _mem.ConversationMemory(
                agent_name, namespace=f"multi:{agent_name}")
        except Exception:
            return None

    def snapshot(self):
        """Plain-dict view used by the web/TUI panels."""
        return {
            "enabled": True,
            "registry": self.registry.path,
            "agents": self.registry.list(),
        }


# ---------------------------------------------------------------------------
# Scheduler integration
# ---------------------------------------------------------------------------
class SchedulerAdapter:
    """Lets the existing Scheduler fire multi-agent tasks.

    `app.Scheduler._fire()` calls
        manager.run_agent(sched["agent"], sched["input"], cb, ...)
    so a schedule whose agent is "" (or "auto") would run nothing useful.
    Wrapping `_fire` here routes such schedules through the orchestrator
    first, then runs the chosen agent — the Scheduler's own logic is
    untouched.
    """

    AUTO_NAMES = ("", "auto", "@auto", "@orchestrator")

    def __init__(self, scheduler, orchestrator):
        self.scheduler = scheduler
        self.orchestrator = orchestrator
        self._orig_fire = scheduler._fire

    def install(self):
        scheduler, adapter = self.scheduler, self

        def routed_fire(sched):
            agent = (sched.get("agent") or "").strip()
            if agent in adapter.AUTO_NAMES:
                choice = adapter.orchestrator.route(sched.get("input", ""))
                agent = choice.get("agent") or ""
                if agent:
                    sched = dict(sched)
                    sched["agent"] = agent
            return adapter._orig_fire(sched)

        scheduler._fire = routed_fire
        return self

    def uninstall(self):
        self.scheduler._fire = self._orig_fire
        return self


def bind_scheduler(scheduler, registry, manager=None):
    """Install the multi-agent routing adapter on a live Scheduler."""
    orch = Orchestrator(registry, manager)
    return SchedulerAdapter(scheduler, orch).install()


# ---------------------------------------------------------------------------
# Singleton used by web.py / termi.py
# ---------------------------------------------------------------------------
_ORCH = None


def get_orchestrator(manager=None, path=REGISTRY_FILE):
    """Return the process-wide Orchestrator, registering agents on demand."""
    global _ORCH
    if _ORCH is None:
        _ORCH = Orchestrator(AgentRegistry(path), manager)
    if manager is not None:
        _ORCH.manager = manager
        try:
            _ORCH.sync_to_manager(manager)
        except Exception:
            pass
    return _ORCH


def reset_singleton():
    global _ORCH
    _ORCH = None


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="multi_agent.py",
                                 description="AgentVibe multi-agent registry")
    sub = ap.add_subparsers(dest="cmd")

    sub.add_parser("list", help="list agents")

    p = sub.add_parser("create", help="create an agent")
    p.add_argument("--name", required=True)
    p.add_argument("--prompt", default="")
    p.add_argument("--handles", default="")
    p.add_argument("--role", default="")
    p.add_argument("--provider", default="")
    p.add_argument("--model", default="")

    p = sub.add_parser("route", help="route a task to the best agent")
    p.add_argument("task")

    p = sub.add_parser("remove", help="remove an agent")
    p.add_argument("name")

    args = ap.parse_args(argv)
    reg = AgentRegistry()
    orch = Orchestrator(reg)

    if args.cmd == "list":
        print(f"AgentVibe agents — {len(reg.agents)}")
        print("=" * 60)
        for a in reg.list():
            print(f"  {a['name']:20s} role={a.get('role',''):12s} "
                  f"handles={','.join(a.get('handles') or []) or '—'}")
        print(f"\nregistry: {reg.path}")
        return 0

    if args.cmd == "create":
        a = reg.add(args.name, args.prompt,
                    [h.strip() for h in args.handles.split(",") if h.strip()],
                    args.role, args.provider, args.model)
        print(f"✓ created agent: {a['name']}")
        return 0

    if args.cmd == "route":
        r = orch.route(args.task)
        print(f"task:    {args.task}")
        print(f"agent:   {r['agent']}")
        print(f"reason:  {r['reason']}")
        print("scores:")
        for c_ in r["candidates"]:
            print(f"   {c_['agent']:20s} {c_['score']:2d}  {c_['hits']}")
        return 0

    if args.cmd == "remove":
        print("✓ removed" if reg.remove(args.name) else "✕ not found")
        return 0 if args.name else 1

    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())

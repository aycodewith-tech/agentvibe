#!/usr/bin/env python3
"""
self_heal.py — AgentVibe feature #1: SELF-DIAGNOSIS / SELF-HEALING

Wraps every tool call and LLM call in a decorator that catches exceptions.
On exception the decorator:

  1. captures the traceback,
  2. asks the *current* LLM to diagnose and propose a patch,
  3. applies that patch to the source file via an ATOMIC write,
  4. reloads the module with importlib,
  5. retries the original call ONCE,
  6. logs every heal event to the AuditLog.

Safety: healing is opt-in via environment (AGENTVIBE_SELF_HEAL=1) or
`enable()`; when disabled the decorator is a transparent pass-through that
still preserves the wrapped function's exact behaviour and signature.

A patch is only applied if it parses as valid Python (ast.parse) and the
file's diff is a pure textual replacement of code that actually exists in
the file — otherwise the heal attempt is aborted and the original exception
propagates unchanged. This makes silent corruption impossible.
"""

import ast
import functools
import importlib
import importlib.util
import json
import os
import re
import sys
import threading
import traceback
from datetime import datetime

# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------
AGENTVIBE_DIR = os.path.expanduser("~/.agentvibe")
HEAL_LOG_FILE = os.path.join(AGENTVIBE_DIR, "self_heal.log")

_ENABLED = os.environ.get("AGENTVIBE_SELF_HEAL", "0") in ("1", "true", "True")
_MAX_HEALS_PER_PROCESS = int(os.environ.get("AGENTVIBE_MAX_HEALS", "3"))

_lock = threading.RLock()
_state = {
    "heals": 0,
    "attempts": 0,
    "succeeded": 0,
    "failed": 0,
    "events": [],
}


def enable():
    """Turn self-healing on for this process."""
    global _ENABLED
    _ENABLED = True
    return _ENABLED


def disable():
    """Turn self-healing off for this process."""
    global _ENABLED
    _ENABLED = False
    return _ENABLED


def is_enabled():
    return _ENABLED


def stats():
    with _lock:
        return dict(_state)


def reset():
    with _lock:
        _state.update({"heals": 0, "attempts": 0, "succeeded": 0,
                       "failed": 0, "events": []})


# ---------------------------------------------------------------------------
# AuditLog bridge — never raises, never imports at module load
# ---------------------------------------------------------------------------
def _audit(kind, action, args, ok, note=""):
    """Write a heal event to app.AuditLog if available; also to the heal log."""
    try:
        app = sys.modules.get("app")
        if app is not None and hasattr(app, "AuditLog"):
            app.AuditLog.write(kind, action, args, ok, note)
            return
    except Exception:
        pass
    try:
        os.makedirs(AGENTVIBE_DIR, exist_ok=True)
        with open(HEAL_LOG_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "ts": datetime.now().isoformat(timespec="seconds"),
                "kind": kind, "action": action, "ok": ok, "note": note,
                "args": str(args)[:500],
            }) + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Atomic write
# ---------------------------------------------------------------------------
def atomic_write(path, text):
    """Write `text` to `path` atomically (tmp file in same dir + os.replace)."""
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = f"{path}.heal.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return True


def _backup(path):
    """Make one timestamped backup next to the source before patching."""
    try:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        bak = f"{path}.bak-heal-{stamp}"
        if not os.path.exists(bak):
            with open(path, "r", encoding="utf-8") as src:
                data = src.read()
            with open(bak, "w", encoding="utf-8") as dst:
                dst.write(data)
        return bak
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# The diagnose-and-patch prompt
# ---------------------------------------------------------------------------
DIAGNOSE_PROMPT = """You are a self-repair module for a Python application.

An exception occurred. Diagnose it and produce a MINIMAL source patch.

File: {file}
Function: {func}
Exception: {exc_type}: {exc_msg}

Traceback:
{tb}

Source of the enclosing function:
```python
{source}
```

Respond with ONLY a JSON object, no prose, no markdown fences:
{{
  "diagnosis": "one sentence explaining the root cause",
  "find": "exact existing snippet to replace (verbatim, may be multiple lines)",
  "replace": "replacement snippet",
  "confidence": 0.0-1.0
}}

Rules:
- "find" MUST appear verbatim exactly once in the file.
- "replace" must be valid Python in that exact position.
- Keep the patch as small as possible.
- If you cannot fix it confidently, respond with
  {{"diagnosis": "unfixable", "find": "", "replace": "", "confidence": 0.0}}
"""


# ---------------------------------------------------------------------------
# Parsing / validating the model's patch proposal
# ---------------------------------------------------------------------------
_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)


def _extract_json(text):
    """Pull the first JSON object out of an LLM reply (fences tolerated)."""
    if not text:
        return None
    t = text.strip()
    m = _FENCE_RE.search(t)
    if m:
        t = m.group(1).strip()
    # find the outermost braces
    start = t.find("{")
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(t)):
        if t[i] == "{":
            depth += 1
        elif t[i] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(t[start:i + 1])
                except Exception:
                    return None
    return None


def _validate_patch(path, find, replace):
    """Return (ok, reason). Verifies the patch is safe to apply."""
    if not find or not isinstance(find, str):
        return False, "empty find snippet"
    if not isinstance(replace, str):
        return False, "replace is not a string"
    try:
        with open(path, "r", encoding="utf-8") as f:
            src = f.read()
    except Exception as e:
        return False, f"cannot read source: {e}"

    count = src.count(find)
    if count == 0:
        return False, "find snippet not present in file"
    if count > 1:
        return False, f"find snippet is ambiguous ({count} occurrences)"

    patched = src.replace(find, replace, 1)
    try:
        ast.parse(patched)
    except SyntaxError as e:
        return False, f"patched source is not valid Python: {e}"
    return True, "ok"


def apply_patch(path, find, replace):
    """Validate then atomically apply a source patch. Returns (ok, msg)."""
    ok, reason = _validate_patch(path, find, replace)
    if not ok:
        return False, reason
    bak = _backup(path)
    try:
        with open(path, "r", encoding="utf-8") as f:
            src = f.read()
        patched = src.replace(find, replace, 1)
        atomic_write(path, patched)
    except Exception as e:
        return False, f"write failed: {e}"
    return True, f"patched (backup: {os.path.basename(bak) or 'none'})"


# ---------------------------------------------------------------------------
# Module reload
# ---------------------------------------------------------------------------
def reload_module_for(path):
    """Reload the module that owns `path`, using importlib. Returns name|''."""
    apath = os.path.abspath(path)
    modname = None
    for name, mod in list(sys.modules.items()):
        mf = getattr(mod, "__file__", None)
        if not mf:
            continue
        try:
            if os.path.abspath(mf) == apath:
                modname = name
                break
        except Exception:
            continue
    if not modname:
        base = os.path.splitext(os.path.basename(apath))[0]
        modname = base if base in sys.modules else None
    if not modname:
        return ""
    # Drop stale bytecode FIRST. Python's source->pyc check is (mtime, size);
    # a patch applied within the same second as the previous compile has the
    # same mtime, so importlib.reload() happily reuses the OLD .pyc and the
    # "healed" code never actually loads. Removing the cache forces a recompile.
    _invalidate_bytecode(apath)
    try:
        mod = sys.modules.get(modname)
        if mod is None:
            importlib.import_module(modname)
        else:
            importlib.reload(mod)
        return modname
    except Exception as e:
        _audit("self_heal", "reload_module", {"module": modname}, False,
               f"reload failed: {e}")
        return ""


def _invalidate_bytecode(path):
    """Delete the cached .pyc for `path` so the next import recompiles it."""
    try:
        cache_dir = importlib.util.cache_from_source(path)
        if os.path.exists(cache_dir):
            os.remove(cache_dir)
    except Exception:
        pass
    # Also nuke any __pycache__ entry matching the stem (cheap, safe).
    try:
        d = os.path.join(os.path.dirname(os.path.abspath(path)), "__pycache__")
        stem = os.path.splitext(os.path.basename(path))[0] + "."
        if os.path.isdir(d):
            for f in os.listdir(d):
                if f.startswith(stem) and f.endswith(".pyc"):
                    try:
                        os.remove(os.path.join(d, f))
                    except Exception:
                        pass
    except Exception:
        pass
    # Bump the source mtime so the (mtime, size) check can never match.
    try:
        st = os.stat(path)
        os.utime(path, (st.st_atime, st.st_mtime + 1))
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Asking the LLM to diagnose
# ---------------------------------------------------------------------------
def _ask_llm(prompt):
    """Send `prompt` to the currently-configured LLM. Returns text or ''.

    Tries, in order:
      1. app.call_llm_tools(...) with the default agent's provider/model/key
      2. app.AgentManager-less fallback: app.PROVIDER_META + app.http_post
    Never raises.
    """
    app = sys.modules.get("app")
    if app is None:
        return ""

    # -- 1. find a provider/model/key from the running manager -------------
    provider = model = key = None
    try:
        mgr = getattr(app, "ACTIVE_MANAGER", None)
        if mgr is not None and hasattr(mgr, "agents"):
            for _n, a in (mgr.agents or {}).items():
                if a.get("type") == "llm" and a.get("provider") and a.get("model"):
                    provider = a["provider"]
                    model = a["model"]
                    key = mgr.resolve_key(provider)
                    if key:
                        break
    except Exception:
        pass

    if not (provider and model and key):
        # -- 2. fall back to env keys -------------------------------------
        try:
            for p, meta in (getattr(app, "PROVIDER_META", {}) or {}).items():
                env = (meta or {}).get("key_env", "")
                k = os.environ.get(env) if env else None
                if k:
                    provider = p
                    model = (meta or {}).get("default_model") or \
                            ((meta or {}).get("models") or [""])[0]
                    key = k
                    break
        except Exception:
            pass

    if not (provider and model and key):
        return ""

    system = "You are a precise Python self-repair engine. Output JSON only."
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": prompt},
    ]

    # Try the app's own call path first (keeps provider quirks identical).
    try:
        if hasattr(app, "call_llm_tools"):
            resp = app.call_llm_tools(provider, key, model, system,
                                      messages, tools=None, max_tokens=1500)
            txt = _resp_text(resp)
            if txt:
                return txt
    except Exception:
        pass

    # Fallback: raw HTTP via app.http_post (openai-compatible adapters).
    try:
        meta = (getattr(app, "PROVIDER_META", {}) or {}).get(provider, {})
        url = meta.get("base_url") or "https://api.openai.com/v1/chat/completions"
        body = {"model": model, "messages": messages, "max_tokens": 1500}
        r = app.http_post(url,
                          headers={"Authorization": f"Bearer {key}",
                                   "Content-Type": "application/json"},
                          json=body, timeout=60)
        data = r.json() if hasattr(r, "json") else json.loads(r.text)
        return _resp_text(data)
    except Exception:
        return ""


def _resp_text(resp):
    """Extract assistant text from the several response shapes app.py uses."""
    if resp is None:
        return ""
    if isinstance(resp, str):
        return resp
    if not isinstance(resp, dict):
        return ""
    # app.call_llm_tools returns {"text": ...} or {"calls": [...]}
    if isinstance(resp.get("text"), str):
        return resp["text"]
    # openai shape
    try:
        ch = resp.get("choices")
        if ch:
            msg = ch[0].get("message") or {}
            if isinstance(msg.get("content"), str):
                return msg["content"]
        if isinstance(resp.get("content"), str):
            return resp["content"]
        # anthropic
        c = resp.get("content")
        if isinstance(c, list):
            out = "".join(p.get("text", "") for p in c if isinstance(p, dict))
            if out:
                return out
    except Exception:
        pass
    return ""


# ---------------------------------------------------------------------------
# The core heal routine
# ---------------------------------------------------------------------------
def _heal(exc, func, args, kwargs, depth=0):
    """Attempt to diagnose+patch+reload for `exc`. Returns (healed, detail)."""
    with _lock:
        if _state["heals"] >= _MAX_HEALS_PER_PROCESS:
            return False, "heal budget exhausted for this process"
        _state["attempts"] += 1

    tb = "".join(traceback.format_exception(type(exc), exc,
                                            exc.__traceback__))

    # Locate the deepest frame that belongs to a real source file.
    path = ""
    lineno = 0
    funcname = getattr(func, "__name__", "?")
    for fs in reversed(traceback.extract_tb(exc.__traceback__)):
        if fs.filename and os.path.exists(fs.filename) and \
                not fs.filename.startswith("<"):
            path = fs.filename
            lineno = fs.lineno
            funcname = fs.name or funcname
            break
    if not path:
        return False, "no source file in traceback"

    source = ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.readlines()
        lo = max(0, lineno - 40)
        hi = min(len(lines), lineno + 40)
        source = "".join(lines[lo:hi])
    except Exception:
        pass

    prompt = DIAGNOSE_PROMPT.format(
        file=path, func=funcname,
        exc_type=type(exc).__name__, exc_msg=str(exc)[:800],
        tb=tb[-3000:], source=source[:4000],
    )

    reply = _ask_llm(prompt)
    proposal = _extract_json(reply)
    if not proposal:
        _audit("self_heal", "diagnose", {"file": path, "func": funcname},
               False, "LLM returned no usable JSON proposal")
        with _lock:
            _state["failed"] += 1
        return False, "no proposal from LLM"

    diagnosis = str(proposal.get("diagnosis", ""))[:400]
    find = proposal.get("find", "")
    replace = proposal.get("replace", "")
    conf = proposal.get("confidence", 0)
    try:
        conf = float(conf)
    except Exception:
        conf = 0.0

    if conf <= 0.0 or not find:
        _audit("self_heal", "diagnose", {"file": path, "func": funcname},
               False, f"low confidence ({conf}): {diagnosis}")
        with _lock:
            _state["failed"] += 1
        return False, f"low confidence: {diagnosis}"

    ok, msg = apply_patch(path, find, replace)
    if not ok:
        _audit("self_heal", "apply_patch", {"file": path}, False,
               f"{msg} | diagnosis: {diagnosis}")
        with _lock:
            _state["failed"] += 1
        return False, msg

    modname = reload_module_for(path)
    with _lock:
        _state["heals"] += 1
        _state["succeeded"] += 1
        _state["events"].append({
            "ts": datetime.now().isoformat(timespec="seconds"),
            "file": path, "func": funcname, "exception": type(exc).__name__,
            "diagnosis": diagnosis, "confidence": conf,
            "module_reloaded": modname, "patch": msg,
        })
    _audit("self_heal", "heal_applied",
           {"file": path, "func": funcname, "confidence": conf},
           True, f"{diagnosis} | {msg} | reloaded={modname or 'n/a'}")
    return True, f"{diagnosis} ({msg})"


# ---------------------------------------------------------------------------
# The decorator
# ---------------------------------------------------------------------------
def self_heal(fn=None, *, label=None, retry=True):
    """Wrap a tool call or LLM call with exception capture + self-repair.

    Works as ``@self_heal`` or ``@self_heal(label="tool:x")``.

    When healing is disabled the wrapper is a straight pass-through: it adds
    no behaviour and re-raises the original exception untouched.
    """
    def decorate(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            if not _ENABLED:
                return func(*args, **kwargs)
            try:
                return func(*args, **kwargs)
            except Exception as exc:
                name = label or f"{getattr(func, '__module__', '?')}." \
                                f"{getattr(func, '__name__', '?')}"
                healed, detail = _heal(exc, func, args, kwargs)
                if not healed or not retry:
                    _audit("self_heal", "heal_failed", {"call": name},
                           False, f"{type(exc).__name__}: {exc} | {detail}")
                    raise
                # Retry ONCE — against the reloaded function, so the
                # patched source is what actually runs.
                target = _resolve_reloaded(func)
                try:
                    return target(*args, **kwargs)
                except Exception as exc2:
                    _audit("self_heal", "retry_failed", {"call": name}, False,
                           f"{type(exc2).__name__}: {exc2}")
                    raise exc2
        wrapper._self_heal_wrapped = True
        return wrapper

    if fn is not None and callable(fn):
        return decorate(fn)
    return decorate


def _resolve_reloaded(func):
    """Re-resolve `func` from its (possibly reloaded) module.

    importlib.reload() rebinds names in the module's dict but does NOT update
    references already held elsewhere — so calling the original `func` object
    again would re-run the *old* code. We look the name up again on the live
    module so the retry actually exercises the patched source.
    """
    modname = getattr(func, "__module__", None)
    name = getattr(func, "__name__", None)
    if not modname or not name:
        return func
    mod = sys.modules.get(modname)
    if mod is None:
        return func
    new = getattr(mod, name, None)
    return new if callable(new) else func


def heal_enabled():  # synonym kept for readability at call sites
    return _ENABLED


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="AgentVibe self-heal utilities")
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--validate", nargs=1, metavar="FILE",
                    help="check a file parses as Python")
    args = ap.parse_args(argv)

    if args.validate:
        try:
            with open(args.validate[0], "r", encoding="utf-8") as f:
                ast.parse(f.read())
            print(f"✓ {args.validate[0]} parses cleanly")
            return 0
        except SyntaxError as e:
            print(f"✕ syntax error: {e}")
            return 1

    print(f"self_heal enabled = {_ENABLED}")
    print(f"max heals/process = {_MAX_HEALS_PER_PROCESS}")
    print(f"stats = {json.dumps(stats(), indent=2)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

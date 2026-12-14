# AgentVibe

**AI agent automation for desktop, web, and terminal** — one engine, four
front-ends, self-healing tools, a plugin/MCP system, persistent memory and
multi-agent orchestration.

AgentVibe is the rebranded, upgraded version of TMEX. The same engine powers a
Tkinter desktop GUI, a responsive web app, a terminal TUI, and a headless CLI.

```
app.py             Desktop app — the engine + GUI
web.py             Web app (Flask) — chat, sessions, plugins, settings, multi-agent
termi.py           Terminal TUI (Rich) — full-screen chat + slash commands
multi_agent.py     Orchestrator + per-agent ConversationMemory namespaces
memory.py          SQLite persistence (~/.agentvibe/memory.db)
plugins.py         Plugin/MCP discovery + auto/manual mode + CLI
self_heal.py       Exception capture -> LLM diagnosis -> atomic patch -> reload
device_settings.py OS/arch/tools/package-manager probe -> ~/.agentvibe/device.json
```

---

## Installation

### 1. Clone

```bash
git clone https://github.com/aycodewith-tech/agentvibe.git
cd agentvibe
```

### 2. Install dependencies (optional but recommended)

The core runs on the Python standard library plus `requests`; the web and
terminal front-ends need one package each.

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

pip install -r requirements.txt

# Optional extras
pip install flask                  # web.py
pip install rich textual           # termi.py
pip install waitress               # production WSGI server for web.py
```

If you prefer the minimal install:

```bash
pip install requests               # required for any LLM call
pip install flask                  # only if you run web.py
pip install rich                   # only if you run termi.py
```

### 3. Set an API key

Export one environment variable (any of the seven providers), or enter keys in
**Settings -> Providers** inside the app.

```bash
export DEEPSEEK_API_KEY=sk-...
# or: OPENAI_API_KEY / ANTHROPIC_API_KEY / GEMINI_API_KEY
#     GROQ_API_KEY / OPENROUTER_API_KEY / MISTRAL_API_KEY
```

### 4. Run

```bash
python3 app.py                     # desktop GUI
python3 web.py                     # web app (opens http://127.0.0.1:8848)
python3 termi.py                   # terminal TUI
```

---

## Quick start by front-end

### Desktop GUI

```bash
python3 app.py
```

Useful flags:

```bash
python3 app.py --selftest          # no-API sanity check
python3 app.py --headless          # run without opening the window
python3 app.py --agent "Auto-Pilot (Agentic)" --input "list files here"
```

### Web app

```bash
python3 web.py                     # binds 127.0.0.1:8848, opens the browser
python3 web.py --port 9000         # custom port
python3 web.py --no-browser        # don't auto-open the browser
python3 web.py --host 127.0.0.1
```

It uses `waitress` when installed and falls back to Flask's development server,
always bound to loopback. The UI has a collapsible sidebar (like
chat.deepseek.com), chat pane, mobile layout, and a **<- Back to chat** button
on every panel (Plugins, Settings, Multi-agent).

### Terminal TUI

```bash
python3 termi.py                   # full-screen chat
python3 termi.py --logo            # print the ASCII logo and exit
python3 termi.py --agent "Researcher"
```

Slash commands include `/help`, `/sessions`, `/plugins`, `/agents`, `/clear`,
`/quit`. `Esc`/`Ctrl+C` exits.

---

## What's included

| # | Feature | Where |
|---|---|---|
| 1 | Self-diagnosis / self-healing | `self_heal.py` |
| 2 | Plugin / MCP system | `plugins.py` |
| 3 | Persistent conversation storage | `memory.py` |
| 4 | Rebrand TMEX -> AgentVibe | `app.py` (user-visible strings only) |
| 5 | Web version | `web.py` |
| 6 | Terminal version | `termi.py` |
| 7 | Multi-agent mode | `multi_agent.py` |
| 8 | Device settings | `device_settings.py` |

### 1. Self-diagnosis / self-healing

Every tool and LLM call is wrapped by a decorator that catches exceptions. On
failure it captures the traceback, asks the current LLM to diagnose and patch,
applies the patch with an atomic write, reloads the module via `importlib` and
retries once. Every heal event is logged to `AuditLog`.

The heal path is opt-in:

```bash
export AGENTVIBE_SELF_HEAL=1
```

Heal events are also appended to `~/.agentvibe/self_heal.log`.

### 2. Plugin / MCP system

`PluginManager` discovers `.py` files in:

```
~/.agentvibe/plugins/
~/.agentvibe/mcp/
```

Each plugin is either `auto` (the agent may call it automatically) or `manual`
(the agent asks "Use plugin X?" first). Modes persist in
`~/.agentvibe/plugin_modes.json`.

CLI:

```bash
python3 plugins.py list
python3 plugins.py modes
python3 plugins.py enable  my_plugin
python3 plugins.py disable my_plugin
python3 plugins.py create  my_plugin --kind plugin
python3 plugins.py install /path/to/plugin.py
python3 plugins.py install /path/to/mcp_server.py --kind mcp
python3 plugins.py call my_plugin --args '{"x": 1}'
```

The same actions are available in the desktop GUI and the web **Plugins** panel.

### 3. Persistent conversation storage

SQLite at `~/.agentvibe/memory.db` with three tables: `sessions`, `messages`,
`memory_entries`. `SessionStore` and `ConversationMemory` in `app.py` delegate
to `memory.py` while keeping their existing public API unchanged.

On start, the app restores the last active session and its messages. The
existing JSON session files still work as a fallback.

### 4. Rebrand

All user-visible "TMEX" strings are now "AgentVibe" — window title, about
dialog, CLI banners. Internal class names and file paths are unchanged, so
existing imports keep working.

### 5. Web version

```bash
python3 web.py
```

Exposes:

```
/                  chat
/api/sessions      sessions
/api/plugins       plugins
/api/settings      settings
/api/multi-agent   multi-agent
```

### 6. Terminal version

`termi.py` renders the AgentVibe ASCII logo and shares the same backend as the
GUI: sessions, memory, plugins, device settings and LLM adapters.

### 7. Multi-agent mode

Create multiple agents with different system prompts and functions;

```bash
python3 - <<'PY'
import multi_agent as ma
o = ma.Orchestrator()
o.add_agent(name="Coder", system_prompt="You write code.", model="deepseek-chat")
print(o.route("write a python script to sort a list"))
PY
```

The orchestrator routes a task to the best agent. Agents are stored in
`~/.agentvibe/multi_agents.json`; each has its own `ConversationMemory`
namespace. It is wired into the desktop GUI (toolbar -> Multi-agent), the web
**Multi-agent** panel, and the existing scheduler so scheduled tasks can target
an agent.

### 8. Device settings

`device_settings.py` detects OS, architecture, distro, Termux, available tools
and the package manager, and persists the result to
`~/.agentvibe/device.json`. The same data is injected into the LLM system
prompt as a context block so tool selection matches the real device.

```bash
python3 device_settings.py              # summary
python3 device_settings.py --refresh    # re-probe
python3 device_settings.py --json       # raw JSON
python3 device_settings.py --context    # system-prompt block
```

Edit or refresh it from the **Device** button in the desktop GUI.

---

## Where data lives

```
~/.agentvibe/
  memory.db              SQLite: sessions, messages, memory_entries
  multi_agents.json      multi-agent roster
  device.json            detected device profile
  plugin_modes.json      plugin auto/manual assignments
  self_heal.log          heal events
  plugins/               your plugins (.py)
  mcp/                   your MCP servers (.py)

settings.json            in the repo folder (created on first save)
```

---

## Providers

| Provider | Adapter | Default model | Key variable |
|---|---|---|---|
| OpenAI | `openai` | `gpt-4o-mini` | `OPENAI_API_KEY` |
| Anthropic | `anthropic` | `claude-sonnet-4-5` | `ANTHROPIC_API_KEY` |
| Google Gemini | `gemini` | `gemini-2.0-flash` | `GEMINI_API_KEY` |
| DeepSeek | `openai` | `deepseek-chat` | `DEEPSEEK_API_KEY` |
| Groq | `openai` | `llama-3.3-70b-versatile` | `GROQ_API_KEY` |
| OpenRouter | `openai` | `openai/gpt-4o-mini` | `OPENROUTER_API_KEY` |
| Mistral | `openai` | `mistral-small-latest` | `MISTRAL_API_KEY` |

---

## Stopping / restarting the web server

If port 8848 is still held by an old server:

```bash
lsof -nP -iTCP:8848 -sTCP:LISTEN          # find the PID
kill <PID>                                 # or, in one line:
lsof -tiTCP:8848 -sTCP:LISTEN | xargs kill

python3 web.py                             # start fresh
```

---

## How to unlock device/app control on Android Termux:**

1. **Wireless debugging over adb** — on-device only. Settings → Developer options → *Wireless debugging* → on → *Pair device with pairing code*. Then:
2. in Termux type:
```
adb pair localhost:<pairing_port>        # the port after the ip
adb connect localhost:<debug_port>
```
Once paired, `adb shell input tap/ swipe/text`, `adb exec-out screencap -p`, `adb shell am start -n <pkg>/<activity>` all work **through the shell UID** — so I *could* drive apps and read the screen. Pairing is per-session and needs you to enter the 6-digit code.

2. **Network/remote ADB** — if you connect from a PC on the same Wi-Fi, that's the same thing from outside; I'd still need the local pairing done on-device for a loopback connect.

3. **Tap-based control without ADB** — none available: no `xdotool`-equivalent, no accessibility service in my toolkit, display is `none` per the probe.

4. You can also instruct AgentVibe to create a permanent device control plugin and save it in the plugins folder after the Wireless adb pairing.
---

## Troubleshooting

- **"No API key for ..."** — set the environment variable for that provider, or
  add the key in Settings -> Providers.
- **Port 8848 in use** — kill the old listener (see above) or use
  `python3 web.py --port 9000`.
- **`ModuleNotFoundError: flask`** — `pip install flask`.
- **`ModuleNotFoundError: rich`** — `pip install rich`.
- **`python3 app.py --selftest` fails on the preset-agent step** — known
  pre-existing issue: four presets reference models not in `PROVIDER_META`.
  This is identical on the original TMEX source and is left unchanged.

---

## License

See `LICENSE`.

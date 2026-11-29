"""AI control. The model (Ollama on this PC, Cloudflare Workers AI, or Claude Code) only PROPOSES steps.
Nothing runs until the person taps Run on the phone, and only the step types below can ever run.
PhoneLink never reads, stores or sends any Claude password, token or API key."""
import json, os, re, shutil, subprocess, tempfile, urllib.error, urllib.parse, urllib.request

OLLAMA = "http://127.0.0.1:11434"
CF_MODEL = "@cf/meta/llama-3.2-3b-instruct"

APPS = {"notepad": "notepad.exe", "calculator": "calc.exe", "paint": "mspaint.exe",
        "explorer": "explorer.exe", "task manager": "taskmgr.exe"}
KEYS = ("enter", "tab", "esc", "back", "up", "down", "left", "right", "space", "win", "alttab",
        "ctrl+a", "ctrl+c", "ctrl+v", "ctrl+x", "ctrl+z", "ctrl+s", "ctrl+f", "ctrl+t", "ctrl+w", "ctrl+l", "win+d")
MEDIA = ("playpause", "next", "prev", "stop", "volup", "voldown", "mute")

SYSTEM = f"""You turn a request into steps that control the user's Windows PC. You cannot see the screen.
Reply with ONLY a JSON object: {{"say": "one short sentence", "steps": [...]}}
Allowed steps (nothing else exists):
{{"do":"open_url","url":"https://..."}}
{{"do":"open_app","name": one of {list(APPS)}}}
{{"do":"type","text":"single line, max 500 characters"}}
{{"do":"key","name": one of {list(KEYS)}}}
{{"do":"media","name": one of {list(MEDIA)}}}
{{"do":"click","button":"l" or "r"}}
{{"do":"scroll","amount": -10 to 10, positive scrolls down}}
{{"do":"wait","seconds": 0.2 to 3}}
Use at most 12 steps. Prefer open_url over typing into a browser. Add a wait after opening something before typing.
If the request needs seeing the screen, is unsafe, or cannot be done with these steps, return "steps": [] and explain in "say"."""


def valid_step(s):
    """Return a cleaned copy of the step, or None."""
    if not isinstance(s, dict):
        return None
    do = s.get("do")
    if do == "open_url":
        url = str(s.get("url", ""))
        p = urllib.parse.urlsplit(url)
        if p.scheme in ("http", "https") and p.netloc and len(url) <= 500 and url.isprintable() and " " not in url:
            return {"do": do, "url": url}
    elif do == "open_app" and s.get("name") in APPS:
        return {"do": do, "name": s["name"]}
    elif do == "type":
        text = s.get("text")
        if isinstance(text, str) and 0 < len(text) <= 500 and text.isprintable():
            return {"do": do, "text": text}
    elif do == "key" and s.get("name") in KEYS:
        return {"do": do, "name": s["name"]}
    elif do == "media" and s.get("name") in MEDIA:
        return {"do": do, "name": s["name"]}
    elif do == "click" and s.get("button") in ("l", "r"):
        return {"do": do, "button": s["button"]}
    elif do in ("scroll", "wait"):
        field, lo, hi = ("amount", -10, 10) if do == "scroll" else ("seconds", 0.2, 3)
        try:
            return {"do": do, field: max(lo, min(hi, float(s[field])))}
        except (KeyError, TypeError, ValueError):
            return None
    return None


def describe(s):
    do = s["do"]
    if do == "open_url":
        return "Open " + s["url"]
    if do == "open_app":
        return "Open " + s["name"]
    if do == "type":
        return f'Type "{s["text"]}"'
    if do in ("key", "media"):
        return f"Press {s['name']}"
    if do == "click":
        return ("Left" if s["button"] == "l" else "Right") + " click where the mouse is"
    if do == "scroll":
        return "Scroll " + ("down" if s["amount"] > 0 else "up")
    return f"Wait {s['seconds']:g}s"


def parse_plan(text):
    """Extract and validate the plan. One bad step rejects the whole plan."""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return text.strip()[:400] or "No answer.", []
    try:
        j = json.loads(m.group(0))
        raw = j.get("steps", [])
        say = str(j.get("say", ""))[:400]
    except (ValueError, AttributeError):
        return "The AI's answer could not be read. Try again.", []
    if not isinstance(raw, list) or len(raw) > 12:
        return "The plan was too long or malformed, so nothing will run.", []
    steps = [valid_step(s) for s in raw]
    if any(s is None for s in steps):
        return "The plan contained a step PhoneLink does not allow, so nothing will run.", []
    return say, steps


def basic_plan(q):
    """Fixed commands that work with no AI at all. Returns None if not recognised."""
    t = q.strip()
    low = t.lower().rstrip(".!")
    if low == "close tab":
        return [{"do": "key", "name": "ctrl+w"}]
    words = {"play": "playpause", "pause": "playpause", "next": "next", "previous": "prev",
             "volume up": "volup", "volume down": "voldown", "mute": "mute"}
    if low in words:
        return [{"do": "media", "name": words[low]}]
    if low.startswith("type "):
        step = valid_step({"do": "type", "text": t[5:]})
        return [step] if step else None
    if low.startswith("press ") and low[6:] in KEYS:
        return [{"do": "key", "name": low[6:]}]
    if low.startswith("search "):
        return [{"do": "open_url", "url": "https://www.google.com/search?q=" + urllib.parse.quote_plus(t[7:][:200])}]
    if low.startswith("open "):
        what = low[5:]
        if what in APPS:
            return [{"do": "open_app", "name": what}]
        sites = {"youtube": "https://www.youtube.com", "netflix": "https://www.netflix.com",
                 "google": "https://www.google.com", "spotify": "https://open.spotify.com"}
        if what in sites:
            return [{"do": "open_url", "url": sites[what]}]
    return None


def find_claude():
    found = shutil.which("claude")
    if found:
        return found
    home = os.path.expanduser("~")
    for p in (os.path.join(home, ".local", "bin", "claude.exe"),
              os.path.join(os.environ.get("APPDATA", ""), "npm", "claude.cmd")):
        if os.path.isfile(p):
            return p
    return None


def ask_claude(q):
    exe = find_claude()
    if not exe:
        return ("No AI is set up on the PC. Install Ollama (free) or add Cloudflare details in the SETUP tab. "
                "These still work: open youtube, search ..., type ..., close tab, play, mute."), []
    # No tools, no MCP servers, no user customizations: Claude can only answer with text.
    cmd = [exe, "-p", "--output-format", "json", "--tools", "", "--strict-mcp-config",
           "--safe-mode", "--no-session-persistence"]
    prompt = f"{SYSTEM}\n\nRequest: {q}"
    try:
        with tempfile.TemporaryDirectory() as empty:
            r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=90, cwd=empty,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        return "Claude took too long. Try again.", []
    except OSError as e:
        return f"Could not start Claude Code ({e}).", []
    try:
        out = json.loads(r.stdout)
        answer, failed = str(out.get("result", "")), bool(out.get("is_error"))
    except (ValueError, AttributeError):
        answer, failed = (r.stderr or r.stdout).strip(), True
    if failed or r.returncode:
        return ("Claude Code error: " + (answer[:250] or f"exit code {r.returncode}")
                + " (open a terminal on the PC and run 'claude' to check you are signed in)"), []
    return parse_plan(answer)


def _json_request(url, body=None, headers=None, timeout=90):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _messages(q):
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": q}]


def ollama_model(settings):
    """The model to use if Ollama is running with at least one model, else None."""
    try:
        names = [m["name"] for m in _json_request(OLLAMA + "/api/tags", timeout=1.5)["models"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    wanted = settings.get("ollama_model")
    return wanted or (names[0] if names else None)


def ask_ollama(q, model):
    try:
        j = _json_request(OLLAMA + "/api/chat",
                          {"model": model, "messages": _messages(q), "stream": False, "format": "json"}, timeout=120)
        return parse_plan(str(j["message"]["content"]))
    except (OSError, ValueError, KeyError, TypeError) as e:
        return f"Ollama did not answer ({e}). Check the model name in SETUP.", []


def ask_cloudflare(q, settings):
    account = urllib.parse.quote(settings["cf_account"], safe="")
    url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{CF_MODEL}"
    try:
        j = _json_request(url, {"messages": _messages(q)}, {"Authorization": "Bearer " + settings["cf_token"]})
        answer = j["result"]["response"]
        return parse_plan(answer if isinstance(answer, str) else json.dumps(answer))
    except urllib.error.HTTPError as e:
        why = "free daily limit reached" if e.code == 429 else f"HTTP {e.code}, check the account ID and token"
        return f"Cloudflare error: {why}.", []
    except (OSError, ValueError, KeyError, TypeError) as e:
        return f"Cloudflare did not answer ({e}).", []


def available(settings):
    if ollama_model(settings):
        return "Ollama on this PC"
    if settings.get("cf_account") and settings.get("cf_token"):
        return "Cloudflare Workers AI"
    return "Claude Code" if find_claude() else None


def plan(q, settings=None):
    """Returns (say, steps, source). Free options come first."""
    settings = settings or {}
    steps = basic_plan(q)
    if steps:
        return "Basic command.", steps, "basic"
    model = ollama_model(settings)
    if model:
        return (*ask_ollama(q, model), "ollama")
    if settings.get("cf_account") and settings.get("cf_token"):
        return (*ask_cloudflare(q, settings), "cloudflare")
    say, steps = ask_claude(q)
    return say, steps, "claude"

"""PhoneLink core: device pairing, mouse/keyboard/gamepad control, screen streaming, web server."""
import asyncio, ctypes, datetime, hashlib, hmac, io, ipaddress, json, os, re, secrets, socket, ssl, subprocess, sys, threading, time
import urllib.request, webbrowser
from concurrent.futures import ThreadPoolExecutor
from aiohttp import web, WSMsgType
import accounts, ai, auth, link, usblink

HTTPS_PORT, HTTP_PORT = 8443, 8080
IS_WIN = sys.platform == "win32"
HOST = socket.gethostname()
_S = None  # the active State (set by start())


def res(*p):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *p)


def data_dir():
    base = os.environ.get("APPDATA") or os.path.expanduser("~/.config")
    d = os.path.join(base, "PhoneLink")
    os.makedirs(d, exist_ok=True)
    return d


def local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def all_ips():
    ips = {local_ip(), "127.0.0.1"}
    try:
        for a in socket.getaddrinfo(HOST, None, socket.AF_INET):
            ips.add(a[4][0])
    except OSError:
        pass
    return sorted(ips)


# ====================== Windows input ======================
if IS_WIN:
    from ctypes import wintypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # real pixels, matches screen capture
    except Exception:
        pass

    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _U)]

VK = {"esc": 0x1B, "tab": 0x09, "enter": 0x0D, "back": 0x08, "left": 0x25, "up": 0x26,
      "right": 0x27, "down": 0x28, "win": 0x5B, "alt": 0x12, "ctrl": 0x11}


def key_tap(name):
    if not IS_WIN:
        return
    u = ctypes.windll.user32
    if name == "alttab":
        u.keybd_event(VK["alt"], 0, 0, 0); u.keybd_event(VK["tab"], 0, 0, 0)
        u.keybd_event(VK["tab"], 0, 2, 0); u.keybd_event(VK["alt"], 0, 2, 0)
    elif name in VK:
        u.keybd_event(VK[name], 0, 0, 0); u.keybd_event(VK[name], 0, 2, 0)


# TV-style remote: only these names can be sent.
TV_KEYS = {"playpause": 0xB3, "next": 0xB0, "prev": 0xB1, "stop": 0xB2, "volup": 0xAF, "voldown": 0xAE,
           "mute": 0xAD, "home": 0xAC, "browserback": 0xA6, "full": 0x7A,
           "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "ok": 0x0D, "back": 0x1B, "space": 0x20}
TV_SITES = {"youtube": "https://www.youtube.com", "netflix": "https://www.netflix.com",
            "prime": "https://www.primevideo.com", "disney": "https://www.disneyplus.com"}


def vk_press(codes):
    if not IS_WIN:
        return
    u = ctypes.windll.user32
    ext = lambda c: 1 if c in (0x25, 0x26, 0x27, 0x28, 0x5B) or c >= 0xA6 else 0
    for c in codes:
        u.keybd_event(c, 0, ext(c), 0)
    for c in reversed(codes):
        u.keybd_event(c, 0, ext(c) | 2, 0)


def tv_press(name):
    if name == "closetab":
        vk_press([VK["ctrl"], ord("W")])
    elif name in TV_SITES:
        webbrowser.open(TV_SITES[name])
    elif name in TV_KEYS:
        vk_press([TV_KEYS[name]])


def run_step(s):
    """Run one step that already passed ai.valid_step."""
    do = s["do"]
    if do == "open_url":
        webbrowser.open(s["url"])
    elif do == "open_app":
        if IS_WIN:
            subprocess.Popen([ai.APPS[s["name"]]])
    elif do == "type":
        type_text(s["text"])
    elif do == "key":
        n = s["name"]
        if "+" in n:
            mod, ch = n.split("+")
            vk_press([VK["ctrl"] if mod == "ctrl" else VK["win"], ord(ch.upper())])
        elif n == "space":
            vk_press([0x20])
        else:
            key_tap(n)
    elif do == "media":
        tv_press(s["name"])
    elif do == "click":
        mouse.click(s["button"])
    elif do == "scroll":
        mouse.scroll(s["amount"] * 40)
    elif do == "wait":
        time.sleep(s["seconds"])


def run_steps(steps, still_allowed):
    for s in steps:
        if not still_allowed():
            return False
        run_step(s)
        time.sleep(0.15)
    return True


# Game keys use hardware scan codes (games ignore plain virtual-key events).
SC = {"x": (0x2D, False), "z": (0x2C, False), "space": (0x39, False), "insert": (0x52, True)}


def game_key(name, down):
    if not IS_WIN or name not in SC:
        return
    sc, ext = SC[name]
    i = INPUT(type=1)
    i.u.ki = KEYBDINPUT(0, sc, 0x8 | (0x1 if ext else 0) | (0 if down else 0x2), 0, 0)
    ctypes.windll.user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))


def type_text(text):
    if not IS_WIN:
        return
    for ch in text:
        for flags in (0x4, 0x4 | 0x2):  # KEYEVENTF_UNICODE down / up
            i = INPUT(type=1)
            i.u.ki = KEYBDINPUT(0, ord(ch), flags, 0, 0)
            ctypes.windll.user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))


def move_abs(nx, ny):
    if IS_WIN:
        u = ctypes.windll.user32
        u.SetCursorPos(int(max(0, min(1, nx)) * u.GetSystemMetrics(0)),
                       int(max(0, min(1, ny)) * u.GetSystemMetrics(1)))


class Mouse:
    def __init__(self):
        self.fx = self.fy = 0.0
        self.u = ctypes.windll.user32 if IS_WIN else None

    def ev(self, flags, dx=0, dy=0, data=0):
        if self.u:
            self.u.mouse_event(flags, dx, dy, data, 0)

    def move(self, dx, dy):
        self.fx += dx; self.fy += dy
        ix, iy = int(self.fx), int(self.fy)
        self.fx -= ix; self.fy -= iy
        if ix or iy:
            self.ev(0x0001, ix, iy)

    def scroll(self, dy):
        self.ev(0x0800, 0, 0, int(-dy * 3) & 0xFFFFFFFF)

    def button(self, b, down):
        self.ev({("l", True): 0x2, ("l", False): 0x4, ("r", True): 0x8, ("r", False): 0x10}[(b, down)])

    def click(self, b):
        self.button(b, True); self.button(b, False)


mouse = Mouse()

# ====================== virtual Xbox controller ======================
pad = None
PAD_ERR = ""
BTN = {}
try:
    import vgamepad as vg
    pad = vg.VX360Gamepad()
    B = vg.XUSB_BUTTON
    # Phone button -> Xbox button. (Gear up/down, handbrake and reset are keyboard keys, see SC.)
    BTN = {
        "cam": B.XUSB_GAMEPAD_B,                 # B   = BeamNG's default camera change
        "menu": B.XUSB_GAMEPAD_BACK,             # Select/Back = BeamNG's default menu
        "horn": B.XUSB_GAMEPAD_LEFT_SHOULDER,    # LB
        "lights": B.XUSB_GAMEPAD_DPAD_LEFT,
        "hazard": B.XUSB_GAMEPAD_DPAD_RIGHT,
        "ignition": B.XUSB_GAMEPAD_LEFT_THUMB,   # L3
    }
except Exception as e:
    PAD_ERR = str(e) or "ViGEmBus driver not installed"


def _notify(client, target, large, small, led, user_data):
    """Game rumble -> phone haptics."""
    S = _S
    if not S or not S.loop:
        return
    msg = json.dumps({"t": "rumble", "l": large, "s": small})
    for w in S.all_ws():
        asyncio.run_coroutine_threadsafe(w.send_str(msg), S.loop)


if pad:
    try:
        pad.register_notification(callback_function=_notify)
    except Exception:
        pass


def pad_reset():
    if pad:
        pad.reset(); pad.update()


# ====================== screen capture ======================
EX = ThreadPoolExecutor(1)
_cap = {}


def grab_screen():
    """Raw pixels plus cursor position, so unchanged frames can be skipped cheaply."""
    import mss
    sct = _cap.get("s") or _cap.setdefault("s", mss.mss())
    mon = next((m for m in sct.monitors[1:] if m["left"] == 0 and m["top"] == 0), sct.monitors[1])
    shot = sct.grab(mon)
    cursor = None
    if IS_WIN:
        pt = POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        cursor = (pt.x - mon["left"], pt.y - mon["top"])
    return shot.size, bytes(shot.raw), cursor


def encode_frame(size, raw, cursor, width, quality):
    from PIL import Image, ImageDraw
    img = Image.frombytes("RGB", size, raw, "raw", "BGRX")
    width = min(width, size[0])
    h = int(size[1] * width / size[0])
    img = img.resize((width, h), Image.BILINEAR, reducing_gap=2.0)
    if cursor:
        cx, cy = cursor[0] * width / size[0], cursor[1] * h / size[1]
        d = ImageDraw.Draw(img)
        d.ellipse([cx - 8, cy - 8, cx + 8, cy + 8], outline="white", width=2)
        d.ellipse([cx - 4, cy - 4, cx + 4, cy + 4], fill="#2f6bff")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


# (width, JPEG quality), best first. The stream steps down when the link is slow.
LEVELS = ((1280, 60), (960, 50), (800, 42), (640, 35))
MAX_IN_FLIGHT = 2


class ScreenStream:
    """Latency control: never have more than MAX_IN_FLIGHT frames the phone has not confirmed.
    Without this, a slow link queues old frames and the picture falls further and further behind."""

    def __init__(self):
        self.sent = []          # send times of unconfirmed frames, oldest first
        self.room = asyncio.Event()
        self.room.set()
        self.rtt = None
        self.level = 1
        self.changed_at = 0.0

    def ack(self):
        if not self.sent:
            return
        now = time.monotonic()
        sample = now - self.sent.pop(0)
        self.rtt = sample if self.rtt is None else self.rtt * 0.8 + sample * 0.2
        if now - self.changed_at > 1.5:
            if self.rtt > 0.18 and self.level < len(LEVELS) - 1:
                self.level, self.changed_at = self.level + 1, now
            elif self.rtt < 0.07 and self.level > 0:
                self.level, self.changed_at = self.level - 1, now
        self.room.set()

    async def run(self, ws, fps=60):
        loop = asyncio.get_running_loop()
        interval, last = 1 / fps, None
        try:
            while not ws.closed:
                if len(self.sent) >= MAX_IN_FLIGHT:
                    self.room.clear()
                    try:
                        await asyncio.wait_for(self.room.wait(), 3)
                    except asyncio.TimeoutError:
                        self.sent.clear()   # confirmation lost: start again
                    continue
                t0 = loop.time()
                size, raw, cursor = await loop.run_in_executor(EX, grab_screen)
                key = (self.level, size, cursor)
                if last is None or last[0] != key or last[1] != raw:
                    last = (key, raw)
                    data = await loop.run_in_executor(EX, encode_frame, size, raw, cursor, *LEVELS[self.level])
                    self.sent.append(time.monotonic())
                    await ws.send_bytes(data)
                await asyncio.sleep(max(0, interval - (loop.time() - t0)))
        except (asyncio.CancelledError, ConnectionResetError):
            pass
        except Exception as e:
            try:
                await ws.send_json({"t": "screen_error", "why": str(e)[:200]})
            except Exception:
                pass


# ====================== pairing / device store ======================
def _h(t):
    return hashlib.sha256(t.encode()).hexdigest()


def write_json(path, data):
    """Replace the file in one step, so closing the program mid-save never signs everyone out."""
    try:
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(path + ".tmp", path)
    except OSError:
        pass


class State:
    def __init__(self, path=None):
        self.lock = threading.RLock()
        self.path = path or os.path.join(data_dir(), "devices.json")
        self.devices = {}     # id -> {name, hash, allowed, added, last_seen}
        self.online = {}      # id -> set(ws)
        self.fails = {}       # ip -> (count, since)
        self.loop = None
        self.running = False
        self.error = ""
        self.pairing = False
        self.code = None
        self.code_exp = 0
        self.code_fails = 0
        self.sessions = {}    # ws -> account name (signed-in connections only)
        self.accounts = accounts.Accounts(os.path.dirname(os.path.abspath(self.path)))
        self.codes = auth.Codes()
        self.nonces = {}      # used account-link nonces -> expiry
        self.publish_now = threading.Event()
        self.usb = None
        self.remote_url, self.remote_status = "", "Off"
        self.tunnel_proc = None
        self.publish_ok = None
        self.settings_path = os.path.join(os.path.dirname(self.path), "settings.json")
        try:
            self.settings = json.load(open(self.settings_path))
        except Exception:
            self.settings = {}
        if not self.settings.get("room"):
            self.settings["room"] = secrets.token_urlsafe(16)
        self.settings.setdefault("remote", True)
        self.save_settings()
        self.room = self.settings["room"]
        self.remote_enabled = bool(self.settings["remote"])
        try:
            self.devices = json.load(open(self.path))
        except Exception:
            self.devices = {}
        if not self.devices:          # first run: pairing on so you can add your phone right away
            self.set_pairing(True)

    # --- persistence
    def save(self):
        with self.lock:
            write_json(self.path, self.devices)

    def save_settings(self):
        with self.lock:
            write_json(self.settings_path, self.settings)

    def set_remote(self, on):
        self.remote_enabled = bool(on)
        self.settings["remote"] = bool(on)
        self.save_settings()
        if not on:
            self.remote_url, self.remote_status = "", "Off"
            p = self.tunnel_proc
            if p:
                try:
                    p.kill()
                except Exception:
                    pass

    def pair_link(self):
        if self.pairing and self.code:
            return f"phonelink://pair?room={self.room}&code={self.code}"
        return ""

    # --- accounts
    def sign_in(self, did, ws, name):
        with self.lock:
            self.sessions[ws] = name
            if did in self.devices:
                self.devices[did]["user"] = name
                self.save()
        self.accounts.touch(name)

    def sign_out(self, did, ws):
        with self.lock:
            self.sessions.pop(ws, None)
            if did in self.devices:
                self.devices[did].pop("user", None)
                self.save()

    def users_online(self):
        with self.lock:
            return set(self.sessions.values())

    def user_of(self, did):
        with self.lock:
            return next((self.sessions[w] for w in self.online.get(did, ()) if w in self.sessions), "")

    def end_account(self, name):
        """Drop every live connection of an account and forget it on all devices."""
        with self.lock:
            for d in self.devices.values():
                if d.get("user", "").lower() == name.lower():
                    d.pop("user")
            self.save()
            live = [w for w, n in self.sessions.items() if n.lower() == name.lower()]
            for w in live:
                del self.sessions[w]
                if self.loop:
                    asyncio.run_coroutine_threadsafe(w.close(), self.loop)

    def set_account_blocked(self, name, blocked):
        self.accounts.set_blocked(name, blocked)
        if blocked:
            self.end_account(name)

    def remove_account(self, name):
        if name.lower() == self.account_email():    # deleting the PC's own account signs the PC out
            self.account_sign_out()
        self.accounts.remove(name)
        self.end_account(name)

    # --- proven email addresses
    def methods(self):
        return auth.methods(self.settings)

    def need_verified(self):
        return any(self.methods().values())

    # --- the PC's own account (the same email and password as on the phone)
    def account_email(self):
        return (self.settings.get("account") or {}).get("email", "")

    def account_begin(self, email, password):
        """Blocking. Returns "ok", "code" (a code was emailed) or a reason."""
        email = link.clean_email(email)
        if not auth.is_email(email):
            return "bademail"
        if not 8 <= len(password) <= 128:
            return "badpass"
        room, key = link.derive(email, password)
        if not self.methods()["email"]:
            return self._set_account(email, room, key)
        code = self.codes.start("pc", email, room, key)
        if not code:
            return "wait"
        try:
            auth.send_mail(self.settings, email, "Your PhoneLink code",
                           f"Your PhoneLink code is {code}\n\nIt works for 10 minutes.")
        except Exception as e:
            self.codes.cancel("pc")
            self.accounts.log(None, HOST, f"could not send email: {e}")
            return "mailfail"
        return "code"

    def account_confirm(self, code):
        data, why = self.codes.check("pc", code.strip())
        if why:
            return why
        if not self.accounts.add_verified(data["email"]):
            return "blocked"
        return self._set_account(data["email"], data["salt"], data["hash"])

    def _set_account(self, email, room, key):
        self.account_sign_out()
        if not self.accounts.add_linked(email):
            return "blocked"
        with self.lock:
            self.settings["account"] = {"email": email, "room": room, "key": key}
            self.save_settings()
        self.accounts.log(email, HOST, "signed in on the PC")
        self.publish_now.set()
        return "ok"

    def account_sign_out(self):
        with self.lock:
            old = self.settings.pop("account", None)
            if not old:
                return
            self.save_settings()
            linked = [i for i, d in self.devices.items() if d.get("linked")]
        for did in linked:
            self.remove(did)
        self.end_account(old["email"])
        self.accounts.log(old["email"], HOST, "signed out on the PC")

    def link_device(self, ip, j):
        """A phone signed in to the same account asks to be let in. Returns (ok, info or reason)."""
        now = time.time()
        ts, nonce, install = str(j.get("ts", ""))[:12], str(j.get("nonce", ""))[:64], str(j.get("install", ""))[:64]
        name = str(j.get("name", ""))[:30] or "Phone"
        with self.lock:
            count, since = self.fails.get("link:" + ip, (0, now))
            if now - since > 60:
                count, since = 0, now
            if count >= 10:
                return False, "locked"
            account = self.settings.get("account")
            good = bool(account) and hmac.compare_digest(
                str(j.get("proof", "")).encode(), link.proof(account["key"], "phone", ts, nonce).encode())
            if not good or len(nonce) < 16 or len(install) < 8:
                self.fails["link:" + ip] = (count + 1, since)
                return False, "nomatch"
            self.nonces = {n: t for n, t in self.nonces.items() if t > now}
            if not ts.isdigit() or abs(now - int(ts)) > 300:
                return False, "clock"
            if nonce in self.nonces:
                return False, "replay"
            self.nonces[nonce] = now + 700
            email = account["email"]
            did = next((i for i, d in self.devices.items() if d.get("install") == install), None)
            if did and not self.devices[did]["allowed"]:
                return False, "blocked"
            if not self.accounts.add_linked(email):
                return False, "blocked"
            did = did or secrets.token_hex(6)
            tok = secrets.token_urlsafe(24)
            self.devices[did] = {"added": now, **self.devices.get(did, {}), "name": name, "hash": _h(tok),
                                 "allowed": True, "last_seen": now, "linked": email, "install": install}
            self.fails.pop("link:" + ip, None)
            self.save()
        self.accounts.log(email, name, "linked with the account")
        return True, {"id": did, "token": tok, "pc": HOST, "check": link.proof(account["key"], "pc", ts, nonce)}

    def resume(self, did):
        """The account this device stays signed in to, or None."""
        with self.lock:
            d = self.devices.get(did, {})
            mine, linked = self.account_email(), d.get("linked")
        if linked:
            return mine if linked == mine and self.accounts.active(mine) else None
        user = d.get("user")
        if not user:
            return None
        need = self.need_verified() and user.lower() != mine     # the PC's own account is trusted
        return user if self.accounts.active(user, need) else None

    def login(self, did, device, name, password, create):
        """Blocking. Returns the reply to send; signing in itself is done by the caller."""
        verify, name = self.methods(), name.strip()
        account = self.settings.get("account")
        if account and not create and name.lower() == account["email"]:
            if self.accounts._locked("d:" + did):
                return {"ok": False, "why": "locked"}
            if not hmac.compare_digest(link.derive(name, password)[1], account["key"]):
                self.accounts._fail("d:" + did)
                return {"ok": False, "why": "wrong"}
            if not self.accounts.add_linked(account["email"]):
                return {"ok": False, "why": "blocked"}
            return {"ok": True, "user": account["email"]}
        if not any(verify.values()):
            ok, info = self.accounts.sign_in(name, password, create, did)
            return {"ok": True, "user": info} if ok else {"ok": False, "why": info}
        if not auth.is_email(name):
            return {"ok": False, "why": "bademail"}
        email = name.lower()
        user = self.accounts.get(email)
        if not create:
            ok, info = self.accounts.sign_in(email, password, False, did)
            if ok and not self.accounts.active(info, True):
                return {"ok": False, "why": "unverified"}
            return {"ok": True, "user": info} if ok else {"ok": False, "why": info}
        if not 6 <= len(password) <= 128:
            return {"ok": False, "why": "badpass"}
        if user and user.get("verified") and user.get("hash"):
            return {"ok": False, "why": "taken"}
        if user and user["blocked"]:
            return {"ok": False, "why": "blocked"}
        salt, hashed = self.accounts.new_password(password)
        code = self.codes.start(did, email, salt, hashed)
        if not code:
            return {"ok": False, "why": "wait"}
        try:
            auth.send_mail(self.settings, email, "Your PhoneLink code",
                           f"Your PhoneLink code is {code}\n\nIt works for 10 minutes. "
                           f"Device: {device}\nIf you did not ask for this, ignore this email.")
        except Exception as e:
            self.codes.cancel(did)
            self.accounts.log(None, device, f"could not send email: {e}")
            return {"ok": False, "why": "mailfail"}
        return {"ok": False, "why": "code_sent", "email": email}

    def confirm_code(self, did, code):
        data, why = self.codes.check(did, code.strip())
        if why:
            return {"ok": False, "why": why}
        if not self.accounts.add_verified(data["email"], data["salt"], data["hash"]):
            return {"ok": False, "why": "blocked"}
        return {"ok": True, "user": data["email"]}

    # --- pairing code
    def new_code(self):
        with self.lock:
            self.code = f"{secrets.randbelow(10 ** 6):06d}"
            self.code_exp = time.time() + 300
            self.code_fails = 0

    def set_pairing(self, on):
        with self.lock:
            self.pairing = bool(on)
            if on:
                self.new_code()
            else:
                self.code = None

    def refresh_code(self):
        with self.lock:
            if self.pairing and (not self.code or time.time() > self.code_exp):
                self.new_code()

    def attempt(self, ip, code, name):
        with self.lock:
            now = time.time()
            c, t0 = self.fails.get(ip, (0, now))
            if now - t0 > 60:
                c, t0 = 0, now
            if c >= 5:
                return False, "locked"
            if not self.pairing:
                return False, "off"
            self.refresh_code()
            if not hmac.compare_digest(code.strip(), self.code or "x"):
                self.fails[ip] = (c + 1, t0)
                self.code_fails += 1
                if self.code_fails >= 5:
                    self.new_code()
                return False, "wrong"
            did, tok = secrets.token_hex(6), secrets.token_urlsafe(24)
            self.devices[did] = {"name": name or "Phone", "hash": _h(tok), "allowed": True,
                                 "added": now, "last_seen": now}
            self.pairing, self.code = False, None   # one phone per pairing session
            self.fails.pop(ip, None)
            self.save()
            return True, {"id": did, "token": tok, "pc": HOST}

    # --- device auth
    def verify(self, did, tok):
        with self.lock:
            d = self.devices.get(did)
            if not d or not hmac.compare_digest(d["hash"], _h(tok or "")):
                return "unknown"
            return "ok" if d["allowed"] else "blocked"

    def connect(self, did, ws):
        with self.lock:
            self.online.setdefault(did, set()).add(ws)
            self.devices[did]["last_seen"] = time.time()
            self.save()

    def disconnect(self, did, ws):
        with self.lock:
            s = self.online.get(did)
            if s:
                s.discard(ws)
                if not s:
                    del self.online[did]
            if did in self.devices:
                self.devices[did]["last_seen"] = time.time()
                self.save()

    def all_ws(self):
        with self.lock:
            return [w for s in self.online.values() for w in s]

    def kick(self, did):
        with self.lock:
            for w in list(self.online.get(did, ())):
                if self.loop:
                    asyncio.run_coroutine_threadsafe(w.close(), self.loop)

    def set_allowed(self, did, allowed):
        with self.lock:
            if did in self.devices:
                self.devices[did]["allowed"] = bool(allowed)
                self.save()
        if not allowed:
            self.kick(did)

    def remove(self, did):
        self.kick(did)
        with self.lock:
            self.devices.pop(did, None)
            self.save()

    def snapshot(self):
        with self.lock:
            return [(i, d["name"], d["allowed"], i in self.online, d["last_seen"])
                    for i, d in sorted(self.devices.items(), key=lambda kv: kv[1]["added"])]


# ====================== TLS certificate (kept between runs so trust persists) ======================
def ensure_cert():
    d = data_dir()
    cp, kp, dp, ipf = (os.path.join(d, n) for n in ("cert.pem", "key.pem", "cert.cer", "ips.txt"))
    ips = all_ips()
    try:
        if open(ipf).read() == ",".join(ips) and os.path.exists(cp) and os.path.exists(kp):
            return cp, kp, dp
    except OSError:
        pass
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "PhoneLink")])
    now = datetime.datetime.utcnow()
    san = [x509.IPAddress(ipaddress.ip_address(i)) for i in ips] + [x509.DNSName("localhost"), x509.DNSName(HOST)]
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=800))
            .add_extension(x509.SubjectAlternativeName(san), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
            .add_extension(x509.KeyUsage(True, False, True, False, False, True, False, False, False), True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
            .sign(key, hashes.SHA256()))
    open(cp, "wb").write(cert.public_bytes(serialization.Encoding.PEM))
    open(dp, "wb").write(cert.public_bytes(serialization.Encoding.DER))
    open(kp, "wb").write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                           serialization.NoEncryption()))
    open(ipf, "w").write(",".join(ips))
    return cp, kp, dp


# ====================== web apps ======================
def make_app(S):
    async def index(r):
        return web.FileResponse(res("web", "index.html"), headers={"Cache-Control": "no-store"})

    async def pair(r):
        try:
            j = await r.json()
        except Exception:
            return web.json_response({"ok": False, "why": "bad"}, status=400)
        ip = r.remote or "?"
        if ip in ("127.0.0.1", "::1"):
            ip = r.headers.get("CF-Connecting-IP", ip)
        ok, info = S.attempt(ip, str(j.get("code", "")), str(j.get("name", "Phone"))[:30])
        if ok:
            return web.json_response({"ok": True, **info})
        return web.json_response({"ok": False, "why": info}, status=403)

    async def link_route(r):
        try:
            j = await r.json()
            assert isinstance(j, dict)
        except Exception:
            return web.json_response({"ok": False, "why": "bad"}, status=400)
        ip = r.remote or "?"
        if ip in ("127.0.0.1", "::1"):
            ip = r.headers.get("CF-Connecting-IP", ip)
        ok, info = S.link_device(ip, j)
        if ok:
            return web.json_response({"ok": True, **info})
        return web.json_response({"ok": False, "why": info}, status=403)

    async def ws_handler(r):
        S.loop = asyncio.get_running_loop()
        ws = web.WebSocketResponse(heartbeat=20, compress=False)  # JPEGs don't compress; skip the delay
        await ws.prepare(r)
        did = r.query.get("id", "")
        st = S.verify(did, r.query.get("token", ""))
        if st != "ok":
            await ws.send_json({"t": "auth", "ok": False, "why": st})
            await ws.close()
            return ws
        S.connect(did, ws)
        device = S.devices[did]["name"]
        linked = bool(S.devices[did].get("linked"))
        user = S.resume(did)
        if user:
            S.sign_in(did, ws, user)
        S.accounts.log(user, device, "connected")
        await ws.send_json({"t": "auth", "ok": True, "pc": HOST, "gamepad": pad is not None, "user": user,
                            "methods": S.methods(), "linked": linked,
                            "pending": None if user else S.codes.email_for(did)})
        stream = ScreenStream()
        screen_task = ai_task = None
        pending = None          # (id, steps) waiting for the person to tap Run
        ai_count = 0
        held, buttons = set(), set()

        def me():
            return S.sessions.get(ws)

        def stop_screen():
            nonlocal screen_task
            if screen_task:
                screen_task.cancel()
                screen_task = None

        def release():
            for k in held:
                game_key(k, False)      # never leave a key stuck down
            for b in buttons:
                mouse.button(b, False)
            held.clear()
            buttons.clear()
            pad_reset()

        async def make_plan(q, n):
            nonlocal pending
            say, steps, source = await asyncio.get_running_loop().run_in_executor(None, ai.plan, q, dict(S.settings))
            if not me() or ws.closed:
                return
            pending = (n, steps) if steps else None
            await ws.send_json({"t": "ai", "id": n, "say": say, "source": source,
                                "steps": [ai.describe(x) for x in steps]})

        async def run_plan(n, steps):
            who = me()
            S.accounts.log(who, device, "AI ran: " + "; ".join(ai.describe(x) for x in steps))
            try:
                ok = await asyncio.get_running_loop().run_in_executor(
                    None, run_steps, steps, lambda: me() == who and not ws.closed)
            except Exception:
                ok = False
            if not ws.closed:
                await ws.send_json({"t": "ai_done", "id": n, "ok": ok})

        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                try:
                    m = json.loads(msg.data)
                    t = m.get("t")
                    if t in ("login", "verify"):
                        loop = asyncio.get_running_loop()
                        try:
                            if t == "login":
                                reply = await loop.run_in_executor(
                                    None, S.login, did, device, str(m.get("u", ""))[:254],
                                    str(m.get("p", ""))[:200], bool(m.get("new")))
                            else:
                                reply = await loop.run_in_executor(None, S.confirm_code, did, str(m.get("code", ""))[:12])
                            if reply["ok"]:
                                S.sign_in(did, ws, reply["user"])
                                S.accounts.log(reply["user"], device, "signed in")
                            else:
                                S.accounts.log(str(m.get("u", ""))[:60], device, "sign-in: " + reply["why"])
                            await ws.send_json({"t": "login", **reply})
                        except Exception as e:      # tell the phone instead of leaving it waiting
                            why = f"{type(e).__name__}: {e}"[:200]
                            S.accounts.log(None, device, "sign-in error: " + why)
                            await ws.send_json({"t": "login", "ok": False, "why": "error", "detail": why})
                        continue
                    if not me():
                        continue            # nothing controls the PC without a signed-in account
                    if t == "logout":
                        S.accounts.log(me(), device, "signed out")
                        stop_screen(); release(); pending = None
                        S.sign_out(did, ws)
                        await ws.send_json({"t": "logged_out"})
                        if linked:              # signing out of a linked phone forgets it completely
                            S.remove(did)
                    elif t == "move":
                        mouse.move(m["dx"], m["dy"])
                    elif t == "scroll":
                        mouse.scroll(m["dy"])
                    elif t == "click":
                        mouse.click(m["b"])
                    elif t == "btn":
                        mouse.button(m["b"], m["d"])
                        (buttons.add if m["d"] else buttons.discard)(m["b"])
                    elif t == "abs":
                        move_abs(m["x"], m["y"])
                    elif t == "text":
                        type_text(m["s"])
                    elif t == "key":
                        key_tap(m["k"])
                    elif t == "tv":
                        tv_press(str(m["k"]))
                    elif t == "screen":
                        if m["on"] and not screen_task:
                            stream = ScreenStream()
                            screen_task = asyncio.create_task(stream.run(ws))
                        elif not m["on"]:
                            stop_screen()
                    elif t == "ack":
                        stream.ack()
                    elif t == "ai":
                        q = str(m.get("q", "")).strip()[:500]
                        if q and (not ai_task or ai_task.done()):
                            ai_count += 1
                            pending = None
                            S.accounts.log(me(), device, "AI asked: " + q)
                            ai_task = asyncio.create_task(make_plan(q, ai_count))
                    elif t == "ai_run":
                        if pending and m.get("id") == pending[0] and (not ai_task or ai_task.done()):
                            n, steps = pending
                            pending = None
                            ai_task = asyncio.create_task(run_plan(n, steps))
                    elif t == "gkey":
                        game_key(m["k"], bool(m["d"]))
                        (held.add if m["d"] else held.discard)(m["k"])
                    elif t == "pad" and pad:
                        pad.left_joystick_float(x_value_float=max(-1, min(1, m["s"])), y_value_float=0)
                        pad.right_trigger_float(value_float=max(0, min(1, m["th"])))
                        pad.left_trigger_float(value_float=max(0, min(1, m["br"])))
                        pad.update()
                    elif t == "gbtn" and pad and m["n"] in BTN:
                        (pad.press_button if m["d"] else pad.release_button)(button=BTN[m["n"]])
                        pad.update()
                except (ValueError, KeyError, TypeError, AttributeError):
                    continue                # ignore one malformed message, keep the connection
        finally:
            stop_screen()
            release()
            S.accounts.log(me(), device, "disconnected")
            with S.lock:
                S.sessions.pop(ws, None)
            S.disconnect(did, ws)
        return ws

    async def ping(r):
        return web.Response(text="ok")

    app = web.Application()
    app.add_routes([web.get("/", index), web.get("/ping", ping), web.post("/pair", pair), web.post("/link", link_route), web.get("/ws", ws_handler)])
    app.router.add_static("/", res("web"), show_index=False)
    return app


def make_helper_app(S, der_path):
    """Plain-HTTP landing page: opens the real app and offers the certificate (public, harmless)."""
    ip = local_ip()
    page = f"""<!doctype html><meta name=viewport content="width=device-width,initial-scale=1">
<title>PhoneLink</title><body style="font-family:-apple-system,system-ui,sans-serif;background:#0e1013;color:#e8eaed;padding:24px;max-width:520px;margin:auto">
<h1>PhoneLink</h1><p>Connected to <b>{HOST}</b>.</p>
<p><a href="https://{ip}:{HTTPS_PORT}/" style="display:block;background:#2f6bff;color:#fff;padding:16px;border-radius:14px;text-align:center;font-weight:700;text-decoration:none">Open PhoneLink</a></p>
<p style="color:#9aa0a6;font-size:14px">Safari will warn once because the PC made its own certificate: tap <b>Show Details</b> then <b>visit this website</b>.</p>
<h3>Optional: remove the warning for good</h3>
<ol style="color:#c8ccd0;font-size:14px;line-height:1.5"><li><a href="/cert.cer" style="color:#6aa0ff">Download the certificate</a> and tap Allow.</li>
<li>Settings &rarr; Profile Downloaded &rarr; Install.</li>
<li>Settings &rarr; General &rarr; About &rarr; Certificate Trust Settings &rarr; turn on PhoneLink.</li></ol>
<p style="color:#9aa0a6;font-size:13px">Do this before adding the app to your Home Screen so the Home Screen app opens without warnings.</p></body>"""

    async def home(r):
        return web.Response(text=page, content_type="text/html")

    async def cer(r):
        return web.FileResponse(der_path, headers={"Content-Type": "application/x-x509-ca-cert"})

    app = web.Application()
    app.add_routes([web.get("/", home), web.get("/cert.cer", cer)])
    return app


def serve_forever(S):
    async def main():
        S.loop = asyncio.get_running_loop()
        cert, key, der = ensure_cert()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key)
        r1 = web.AppRunner(make_app(S)); await r1.setup()
        await web.TCPSite(r1, "0.0.0.0", HTTPS_PORT, ssl_context=ctx).start()
        r2 = web.AppRunner(make_helper_app(S, der)); await r2.setup()
        await web.TCPSite(r2, "0.0.0.0", HTTP_PORT).start()
        S.running = True
        await asyncio.Event().wait()

    try:
        asyncio.run(main())
    except Exception as e:
        S.error = str(e)


# ====================== internet access (Cloudflare quick tunnel) ======================
CF_URL = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"


def ensure_cloudflared(S):
    p = os.path.join(data_dir(), "cloudflared.exe")
    if os.path.exists(p) and os.path.getsize(p) > 10000000:
        return p
    S.remote_status = "Downloading remote helper (one time)..."
    tmp = p + ".part"
    urllib.request.urlretrieve(CF_URL, tmp)
    os.replace(tmp, p)
    return p


def tunnel_loop(S):
    while True:
        if not S.remote_enabled:
            S.remote_url, S.remote_status = "", "Off"
            time.sleep(1)
            continue
        if not IS_WIN:
            S.remote_status = "Windows only"
            time.sleep(5)
            continue
        if not S.running:
            time.sleep(1)
            continue
        try:
            exe = ensure_cloudflared(S)
        except Exception as e:
            S.remote_status = f"Download failed ({e}). Retrying..."
            time.sleep(15)
            continue
        S.remote_status = "Connecting..."
        proc = None
        try:
            proc = subprocess.Popen([exe, "tunnel", "--url", f"https://127.0.0.1:{HTTPS_PORT}",
                                     "--no-tls-verify", "--no-autoupdate"],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                    creationflags=0x08000000)
            S.tunnel_proc = proc
            for line in proc.stdout:
                m = re.search(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com", line)
                if m and not S.remote_url:
                    S.remote_url, S.remote_status = m.group(0), "Online"
                if not S.remote_enabled:
                    break
        except Exception as e:
            S.remote_status = f"Helper error ({e})"
        if proc:
            proc.kill()
        S.tunnel_proc = None
        if S.remote_enabled:
            S.remote_url, S.remote_status = "", "Reconnecting..."
        time.sleep(3)


def endpoint_payload(S):
    return {"wan": S.remote_url, "lan": f"https://{local_ip()}:{HTTPS_PORT}"}


def _publish(room, payload):
    req = urllib.request.Request(f"https://ntfy.sh/pl-{room}", data=json.dumps(payload).encode(), method="POST")
    urllib.request.urlopen(req, timeout=10).read()


def publisher_loop(S):
    last_t, last = 0, None
    while True:
        try:
            if S.running:
                p = endpoint_payload(S)
                account = (S.settings.get("account") or {}).get("room")
                state = (p, account)
                if state != last or time.time() - last_t > 1800:
                    for room in filter(None, (S.room, account)):
                        _publish(room, dict(p, t=int(time.time())))
                    last, last_t = state, time.time()
                    S.publish_ok = True
        except Exception:
            S.publish_ok = False
        S.publish_now.wait(10)
        S.publish_now.clear()


def start(S):
    global _S
    _S = S
    for target in (serve_forever, tunnel_loop, publisher_loop):
        threading.Thread(target=target, args=(S,), daemon=True).start()
    S.usb = usblink.Bridge(HTTPS_PORT)
    S.usb.start()

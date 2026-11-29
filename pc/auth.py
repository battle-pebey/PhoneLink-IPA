"""Proving an email address is real: a code sent by email, or Google sign-in (device flow).
Both need the PC owner's own settings (SETUP tab). Nothing secret is built into the program."""
import base64, json, re, secrets, smtplib, ssl, threading, time, urllib.error, urllib.parse, urllib.request
from email.message import EmailMessage

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
GOOGLE_DEVICE = "https://oauth2.googleapis.com/device/code"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"


def is_email(s):
    return len(s) <= 254 and bool(EMAIL_RE.fullmatch(s))


def methods(settings):
    return {"email": bool(settings.get("mail_user") and settings.get("mail_password")),
            "google": bool(settings.get("google_client_id") and settings.get("google_client_secret"))}


def send_mail(settings, to, subject, text):
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = settings["mail_user"], to, subject
    msg.set_content(text)
    host = settings.get("mail_host") or "smtp.gmail.com"
    with smtplib.SMTP_SSL(host, 465, timeout=20, context=ssl.create_default_context()) as s:
        s.login(settings["mail_user"], settings["mail_password"].replace(" ", ""))
        s.send_message(msg)


class Codes:
    """One pending email confirmation per device. Kept on the PC so it survives the phone switching apps."""
    LIFE, TRIES, GAP, PER_HOUR = 600, 5, 60, 5

    def __init__(self):
        self.lock = threading.Lock()
        self.pending, self.sent = {}, []     # sent: (time, device, email)

    def start(self, device, email, salt, hashed):
        """Returns the new code, or None if codes are being requested too often."""
        now = time.time()
        with self.lock:
            self.sent = [x for x in self.sent if now - x[0] < 3600]
            mine = [x for x in self.sent if x[1] == device or x[2] == email]
            if len(mine) >= self.PER_HOUR or any(now - x[0] < self.GAP for x in mine):
                return None
            code = f"{secrets.randbelow(1000000):06d}"
            self.sent.append((now, device, email))
            self.pending[device] = {"email": email, "salt": salt, "hash": hashed, "code": code,
                                    "expires": now + self.LIFE, "tries": 0}
            return code

    def email_for(self, device):
        p = self.pending.get(device)
        return p["email"] if p and time.time() < p["expires"] else None

    def cancel(self, device):
        with self.lock:
            self.pending.pop(device, None)

    def check(self, device, code):
        """Returns (pending data, None) on success, otherwise (None, reason)."""
        with self.lock:
            p = self.pending.get(device)
            if not p or time.time() >= p["expires"]:
                self.pending.pop(device, None)
                return None, "expired"
            p["tries"] += 1
            if secrets.compare_digest(code.encode(), p["code"].encode()):
                return self.pending.pop(device), None
            if p["tries"] >= self.TRIES:
                self.pending.pop(device)
                return None, "expired"
            return None, "badcode"


def _post(url, data):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode())
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return json.load(e)
        except ValueError:
            return {"error": f"HTTP {e.code}"}


def google_start(settings):
    j = _post(GOOGLE_DEVICE, {"client_id": settings["google_client_id"], "scope": "openid email"})
    if "device_code" not in j:
        raise RuntimeError(str(j.get("error_description") or j.get("error") or j.get("error_code") or "no code"))
    url = str(j.get("verification_url") or j.get("verification_uri") or "")
    parts = urllib.parse.urlsplit(url)
    host = parts.hostname or ""
    if parts.scheme != "https" or not (host == "google.com" or host.endswith(".google.com")):
        raise RuntimeError("unexpected sign-in address")
    j["verification_url"] = url
    return j


def google_email(id_token, client_id):
    """Read the email from an ID token received directly from Google's token address over HTTPS."""
    body = id_token.split(".")[1]
    c = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    if (c.get("aud") != client_id or c.get("iss") not in ("https://accounts.google.com", "accounts.google.com")
            or c.get("exp", 0) < time.time() or c.get("email_verified") not in (True, "true")
            or not is_email(str(c.get("email", "")))):
        raise RuntimeError("Google did not return a verified email")
    return c["email"].lower()


def google_wait(settings, start, still_wanted):
    """Block until the person approves. Returns the verified email, or None if replaced by a newer attempt."""
    interval = max(1, int(start.get("interval", 5)))
    end = time.time() + min(1800, int(start.get("expires_in", 600)))
    while time.time() < end:
        time.sleep(interval)
        if not still_wanted():
            return None
        try:
            j = _post(GOOGLE_TOKEN, {"client_id": settings["google_client_id"],
                                     "client_secret": settings["google_client_secret"],
                                     "device_code": start["device_code"],
                                     "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
        except OSError:
            continue        # network hiccup: keep waiting
        if "id_token" in j:
            return google_email(j["id_token"], settings["google_client_id"])
        err = j.get("error")
        if err == "slow_down":
            interval += 5
        elif err != "authorization_pending":
            raise RuntimeError(str(j.get("error_description") or err))
    raise RuntimeError("the code expired")

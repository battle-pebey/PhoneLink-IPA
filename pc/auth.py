"""Proving an email address is real with a code sent by email.
Needs the PC owner's own mail settings (SETUP tab). Nothing secret is built into the program."""
import re, secrets, smtplib, ssl, threading, time
from email.message import EmailMessage

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")


def is_email(s):
    return len(s) <= 254 and bool(EMAIL_RE.fullmatch(s))


def methods(settings):
    return {"email": bool(settings.get("mail_user") and settings.get("mail_password"))}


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

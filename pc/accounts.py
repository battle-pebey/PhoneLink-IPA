"""Accounts stored on this PC, plus a log of who connected and what they started."""
import hashlib, hmac, json, os, re, secrets, threading, time
import auth

NAME_RE = re.compile(r"[A-Za-z0-9_.-]{2,20}")
ITERATIONS = 200_000
LOG_LIMIT = 512 * 1024


def _hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), ITERATIONS).hex()


class Accounts:
    def __init__(self, folder):
        self.path = os.path.join(folder, "accounts.json")
        self.log_path = os.path.join(folder, "activity.log")
        self.lock = threading.RLock()
        self.fails = {}   # name or device -> (count, since)
        try:
            with open(self.path, encoding="utf-8") as f:
                self.users = json.load(f)
        except FileNotFoundError:
            self.users = {}
        except (OSError, ValueError):
            # Keep the damaged file for the owner instead of silently overwriting it.
            try:
                os.replace(self.path, self.path + ".bad")
            except OSError:
                pass
            self.users = {}

    def save(self):
        with self.lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.users, f, indent=1)
            os.replace(tmp, self.path)

    def _locked(self, key):
        count, since = self.fails.get(key, (0, 0))
        return count >= 5 and time.time() - since < 60

    def _fail(self, key):
        count, since = self.fails.get(key, (0, time.time()))
        if time.time() - since >= 60:
            count, since = 0, time.time()
        self.fails[key] = (count + 1, since)

    def sign_in(self, name, password, create, device):
        """Returns (ok, account name or reason)."""
        name, key = name.strip(), name.strip().lower()
        with self.lock:
            if self._locked("d:" + device) or self._locked("u:" + key):
                return False, "locked"
            if not (NAME_RE.fullmatch(name) or auth.is_email(name)):
                return False, "badname"
            if not 6 <= len(password) <= 128:
                return False, "badpass"
            user = self.users.get(key)
            if create:
                if user:
                    return False, "taken"
                salt = secrets.token_hex(16)
                user = self.users[key] = {"name": name, "salt": salt, "hash": _hash(password, salt),
                                          "blocked": False, "added": time.time(), "last_seen": time.time()}
                self.save()
                return True, name
            salt = user.get("salt", "00" * 16) if user else "00" * 16
            good = hmac.compare_digest(_hash(password, salt), user.get("hash", "") if user else "")
            if not good:
                self._fail("d:" + device)
                self._fail("u:" + key)
                return False, "wrong"
            if user["blocked"]:
                return False, "blocked"
            return True, user["name"]

    def active(self, name, need_verified=False):
        user = self.users.get((name or "").lower())
        return bool(user and not user["blocked"] and (user.get("verified") or not need_verified))

    def get(self, name):
        return self.users.get(name.strip().lower())

    @staticmethod
    def new_password(password):
        salt = secrets.token_hex(16)
        return salt, _hash(password, salt)

    def add_verified(self, email, salt=None, hashed=None):
        """Create or update an account whose email has just been proven. Returns False if blocked."""
        with self.lock:
            key = email.lower()
            user = self.users.setdefault(key, {"name": key, "blocked": False, "added": time.time()})
            if user["blocked"]:
                return False
            user.update(verified=True, last_seen=time.time())
            if hashed:
                user.update(salt=salt, hash=hashed)
            self.save()
            return True

    def add_linked(self, email):
        """List the PC's own account so it can be seen and blocked. Returns False if blocked."""
        with self.lock:
            user = self.users.setdefault(email.lower(), {"name": email.lower(), "blocked": False,
                                                        "added": time.time(), "last_seen": time.time()})
            if user["blocked"]:
                return False
            try:
                self.save()
            except OSError:
                pass
            return True

    def touch(self, name):
        with self.lock:
            user = self.users.get(name.lower())
            if user:
                user["last_seen"] = time.time()
                try:
                    self.save()
                except OSError:
                    pass    # only the "last seen" time is lost; never drop the connection for it

    def set_blocked(self, name, blocked):
        with self.lock:
            user = self.users.get(name.lower())
            if user:
                user["blocked"] = bool(blocked)
                self.save()

    def remove(self, name):
        with self.lock:
            if self.users.pop(name.lower(), None):
                self.save()

    def snapshot(self):
        with self.lock:
            return [(u["name"], u["blocked"], u["last_seen"]) for _, u in sorted(self.users.items())]

    def log(self, who, device, what):
        clean = lambda s: " ".join(str(s).split())[:300]
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {clean(who or '-')}  [{clean(device)}]  {clean(what)}\n"
        with self.lock:
            try:
                if os.path.exists(self.log_path) and os.path.getsize(self.log_path) > LOG_LIMIT:
                    os.replace(self.log_path, self.log_path + ".old")
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(line)
            except OSError:
                pass

    def recent(self, n=50):
        try:
            with open(self.log_path, encoding="utf-8") as f:
                return f.readlines()[-n:]
        except OSError:
            return []

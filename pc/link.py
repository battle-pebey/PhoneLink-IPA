"""One account on the PC and the phone, with no central server.

Both sides turn the same email and password into the same two secrets:
  room  where the PC posts its current address, so the phone can find it anywhere
  key   what the phone proves it knows before the PC lets it in
ios/PhoneLink/Account.swift must produce exactly the same values."""
import hashlib, hmac, unicodedata

ROUNDS = 600_000


def clean_email(email):
    return email.strip().lower()


def derive(email, password):
    """Returns (room, key)."""
    master = hashlib.pbkdf2_hmac("sha256", unicodedata.normalize("NFC", password).encode(),
                                 b"phonelink-v1:" + clean_email(email).encode(), ROUNDS, 32)
    room = "a" + hmac.new(master, b"room", hashlib.sha256).hexdigest()[:40]
    key = hmac.new(master, b"link", hashlib.sha256).hexdigest()
    return room, key


def proof(key, side, ts, nonce):
    """side is "phone" or "pc", so neither answer can be replayed as the other."""
    return hmac.new(bytes.fromhex(key), f"{side}|{ts}|{nonce}".encode(), hashlib.sha256).hexdigest()

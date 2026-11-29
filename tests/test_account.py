"""One account on PC and phone: link over HTTPS as the app does, stay signed in, sign out."""
import asyncio, os, secrets, sys, tempfile, time
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pc"))
import core, link
from aiohttp import ClientSession

# the same values tests/swift/main.swift expects from the iPhone code
VECTOR = link.derive("  Sam@Example.com ", "pässword 123")
assert VECTOR == ("ae87046bac5dedcbb710e75828a339f44dd1e4cde",
                  "51b059f768d50e9a59f046795a9e5f7ca33165067c50f02ae1acf779d971e3dd")
assert link.proof(VECTOR[1], "phone", "1700000000", "abcdefghijklmnop") == "52212570551443a7c23eb3fab24e0d37e02be7b4d14507d2e802d74cec78bde8"

EMAIL, PASSWORD = "sam@example.com", "long password 1"


async def reply(ws, kind):
    while True:
        m = await ws.receive_json(timeout=15)
        if m["t"] == kind:
            return m


async def main():
    published = []
    core._publish = lambda room, payload: published.append(room)
    S = core.State()
    S.set_remote(False)
    core.start(S)
    for _ in range(100):
        if S.running:
            break
        await asyncio.sleep(0.2)
    assert S.running, f"server did not start: {S.error}"
    base = f"https://127.0.0.1:{core.HTTPS_PORT}"

    # the PC signs in
    assert S.account_begin("not-an-email", PASSWORD) == "bademail"
    assert S.account_begin(EMAIL, "short") == "badpass"
    assert S.account_begin("  SAM@example.com", PASSWORD) == "ok"
    room, key = link.derive(EMAIL, PASSWORD)
    for _ in range(100):
        if room in published:
            break
        await asyncio.sleep(0.2)
    assert room in published and S.room in published, "address not published for the account"
    assert PASSWORD not in open(S.settings_path).read()

    async with ClientSession() as c:
        async def ask(k, install="phone-one-1234", ts=None, nonce=None):
            ts = ts or str(int(time.time()))
            nonce = nonce or secrets.token_hex(16)
            r = await c.post(base + "/link", ssl=False, json={
                "ts": ts, "nonce": nonce, "name": "iPhone", "install": install,
                "proof": link.proof(k, "phone", ts, nonce)})
            return await r.json(), ts, nonce

        def socket(d):
            return c.ws_connect(f"{base}/ws?id={d['id']}&token={d['token']}", ssl=False)

        bad, *_ = await ask(link.derive(EMAIL, "wrong password")[1])
        assert bad == {"ok": False, "why": "nomatch"}, bad
        assert (await ask(key, ts=str(int(time.time()) - 4000)))[0]["why"] == "clock"
        d, ts, nonce = await ask(key)
        assert d["ok"] and d["check"] == link.proof(key, "pc", ts, nonce), d
        assert (await ask(key, ts=ts, nonce=nonce))[0]["why"] == "replay"

        # signed in without typing anything, and still signed in the next time
        for _ in range(2):
            async with socket(d) as ws:
                a = await reply(ws, "auth")
                assert a["user"] == EMAIL and a["linked"], a
        again = core.State()        # after restarting the PC program
        assert again.account_email() == EMAIL and again.resume(d["id"]) == EMAIL
        d2, *_ = await ask(key)
        assert d2["id"] == d["id"] and len(S.devices) == 1, "the same phone was listed twice"
        d = d2
        print("link OK")

        # blocking on the PC keeps the phone out, even if it links again
        S.set_allowed(d["id"], False)
        assert (await ask(key))[0]["why"] == "blocked"
        S.set_allowed(d["id"], True)
        S.set_account_blocked(EMAIL, True)
        assert (await ask(key))[0]["why"] == "blocked"
        S.set_account_blocked(EMAIL, False)

        # sign out on the phone
        d, *_ = await ask(key)
        async with socket(d) as ws:
            await reply(ws, "auth")
            await ws.send_json({"t": "logout"})
            await reply(ws, "logged_out")
        for _ in range(50):
            if d["id"] not in S.devices:
                break
            await asyncio.sleep(0.1)
        async with socket(d) as ws:
            assert (await reply(ws, "auth"))["why"] == "unknown"
        print("phone sign-out OK")

        # sign out on the PC disconnects linked phones; signing back in lets them return
        d, *_ = await ask(key)
        async with socket(d) as ws:
            await reply(ws, "auth")
            await asyncio.get_running_loop().run_in_executor(None, S.account_sign_out)
            m = await ws.receive(timeout=10)
            assert m.type.name in ("CLOSE", "CLOSED", "CLOSING"), m
        assert not S.devices and (await ask(key))[0]["why"] == "nomatch"
        assert S.account_begin(EMAIL, PASSWORD) == "ok" and (await ask(key))[0]["ok"]
        print("PC sign-out OK")

        # a phone paired by QR code can sign in with the same account too
        S.set_pairing(True)
        q = await (await c.post(base + "/pair", json={"code": S.code, "name": "QR"}, ssl=False)).json()
        async with socket(q) as ws:
            await reply(ws, "auth")
            await ws.send_json({"t": "login", "u": EMAIL, "p": "nope nope", "new": False})
            assert (await reply(ws, "login"))["why"] == "wrong"
            await ws.send_json({"t": "login", "u": EMAIL.upper(), "p": PASSWORD, "new": False})
            assert (await reply(ws, "login"))["ok"]
        print("QR phone with account OK")

        S.remove_account(EMAIL)
        assert not S.account_email() and S.accounts.get(EMAIL) is None

        # guessing is slowed down
        why = [(await ask("00" * 32))[0]["why"] for _ in range(12)]
        assert why[-1] == "locked", why
        print("rate limit OK")


asyncio.run(main())
os._exit(0)

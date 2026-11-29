"""Email codes, Google device sign-in and AI providers, with stand-ins for the outside services."""
import asyncio, base64, json, os, sys, tempfile, time
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pc"))
import ai, auth, core
from aiohttp import web, ClientSession

mail, approve = [], {"ok": False, "verified": True}
auth.send_mail = lambda settings, to, subject, text: mail.append((to, text))


def fake_post(url, data):
    if url == auth.GOOGLE_DEVICE:
        return {"device_code": "d", "user_code": "ABCD-EFGH", "verification_url": "https://www.google.com/device", "interval": 1}
    if not approve["ok"]:
        return {"error": "authorization_pending"}
    claims = {"aud": "cid", "iss": "https://accounts.google.com", "exp": time.time() + 60,
              "email": "G.User@gmail.com", "email_verified": approve["verified"]}
    return {"id_token": "x." + base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=") + ".y"}


auth._post = fake_post


async def reply(ws, kind):
    while True:
        m = await ws.receive_json(timeout=15)
        if m["t"] == kind:
            return m


async def main():
    S = core.State()
    S.settings.update(mail_user="owner@example.com", mail_password="pw", google_client_id="cid", google_client_secret="s")
    runner = web.AppRunner(core.make_app(S)); await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 8767).start()
    S.set_pairing(True)
    base = "http://127.0.0.1:8767"
    async with ClientSession() as c:
        r = await (await c.post(base + "/pair", json={"code": S.code, "name": "CI"})).json()
        url = f"{base}/ws?id={r['id']}&token={r['token']}"
        ws = await c.ws_connect(url)
        a = await reply(ws, "auth"); assert a["methods"] == {"email": True, "google": True}, a

        async def login(u, p, new):
            await ws.send_json({"t": "login", "u": u, "p": p, "new": new}); return await reply(ws, "login")

        async def verify(code):
            await ws.send_json({"t": "verify", "code": code}); return await reply(ws, "login")

        assert (await login("Sam", "secret1", True))["why"] == "bademail"
        assert (await login("a@b.com\nBcc: x@y.com", "secret1", True))["why"] == "bademail"
        assert (await login("sam@example.com", "secret1", True))["why"] == "code_sent"
        assert mail[-1][0] == "sam@example.com" and S.accounts.get("sam@example.com") is None
        code = mail[-1][1].split("code is ")[1][:6]
        assert (await login("sam@example.com", "secret1", True))["why"] == "wait"
        await ws.close(); ws = await c.ws_connect(url)      # phone left to read the email
        assert (await reply(ws, "auth"))["pending"] == "sam@example.com"
        assert (await verify("000000" if code != "000000" else "111111"))["why"] == "badcode"
        assert (await verify(code))["ok"]
        await ws.send_json({"t": "logout"}); await reply(ws, "logged_out")
        assert (await login("sam@example.com", "wrongpw", False))["why"] == "wrong"
        assert (await login("sam@example.com", "secret1", False))["ok"]
        print("email OK")

        await ws.send_json({"t": "logout"}); await reply(ws, "logged_out")
        await ws.send_json({"t": "google"}); g = await reply(ws, "google"); assert g["code"] == "ABCD-EFGH", g
        await ws.close(); approve["ok"] = True; await asyncio.sleep(2)   # approved while the phone was away
        ws = await c.ws_connect(url); a = await reply(ws, "auth"); assert a["user"] == "g.user@gmail.com", a
        await ws.send_json({"t": "logout"}); await reply(ws, "logged_out")
        await ws.send_json({"t": "google"}); await reply(ws, "google")
        assert (await reply(ws, "login"))["user"] == "g.user@gmail.com"   # approved while connected
        await ws.send_json({"t": "logout"}); await reply(ws, "logged_out")
        approve["verified"] = False
        await ws.send_json({"t": "google"}); await reply(ws, "google")
        assert (await reply(ws, "login"))["why"] == "google"
        print("google OK")

        S.accounts.sign_in("OldName", "secret1", True, "x")
        assert not S.accounts.active("OldName", S.need_verified())
        assert (await login("OldName", "secret1", False))["why"] == "bademail"
        await ws.close()
    await runner.cleanup()

    ai.ollama_model = lambda s: "m"
    ai._json_request = lambda *a, **k: {"message": {"content": '{"say":"ok","steps":[{"do":"key","name":"ctrl+w"}]}'}}
    assert ai.plan("shut that page", {})[1:] == ([{"do": "key", "name": "ctrl+w"}], "ollama")
    ai.ollama_model = lambda s: None
    ai._json_request = lambda *a, **k: {"result": {"response": '{"say":"no","steps":[{"do":"shell","cmd":"x"}]}'}}
    say, steps, source = ai.plan("do it", {"cf_account": "a", "cf_token": "t"})
    assert source == "cloudflare" and steps == [], (say, steps)
    print("ai OK")

asyncio.run(main())
os._exit(0)

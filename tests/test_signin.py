"""Pair, create an account and sign in against the real server over HTTPS, as the phone does."""
import asyncio, os, sys, tempfile
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pc"))
import core
from aiohttp import ClientSession


async def reply(ws, kind):
    while True:
        m = await ws.receive_json(timeout=15)
        if m["t"] == kind:
            return m


async def main():
    S = core.State()
    S.set_remote(False)
    core.threading.Thread(target=core.serve_forever, args=(S,), daemon=True).start()
    core._S = S
    for _ in range(100):
        if S.running:
            break
        await asyncio.sleep(0.2)
    assert S.running, f"server did not start: {S.error}"
    S.set_pairing(True) if not S.pairing else None
    S.refresh_code()
    base = f"https://127.0.0.1:{core.HTTPS_PORT}"
    async with ClientSession() as c:
        r = await (await c.post(base + "/pair", json={"code": S.code, "name": "CI"}, ssl=False)).json()
        assert r["ok"], r
        async with c.ws_connect(f"{base}/ws?id={r['id']}&token={r['token']}", ssl=False) as ws:
            assert (await reply(ws, "auth"))["ok"]
            for new in (True, False):
                await ws.send_json({"t": "login", "u": "Tester", "p": "secret1", "new": new})
                m = await reply(ws, "login")
                print("create" if new else "sign in", m)
                assert m["ok"], m
        # a failure while saving must be reported, not hang
        S.accounts.save = lambda: (_ for _ in ()).throw(PermissionError("test"))
        async with c.ws_connect(f"{base}/ws?id={r['id']}&token={r['token']}", ssl=False) as ws:
            await reply(ws, "auth")
            await ws.send_json({"t": "logout"})
            await ws.send_json({"t": "login", "u": "Other", "p": "secret1", "new": True})
            m = await reply(ws, "login")
            print("forced error", m)
            assert m["why"] == "error", m
    print("OK")

asyncio.run(main())
os._exit(0)

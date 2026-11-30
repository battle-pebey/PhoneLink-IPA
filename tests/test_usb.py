"""The USB link against the real server: link an account and open the websocket through the cable path.
The iPhone is a stand-in here; tests/usb_swift.py runs the real iPhone code on macOS."""
import asyncio, os, secrets, socket, sys, tempfile, threading, time
os.environ["APPDATA"] = os.environ["HOME"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pc"))
sys.path.insert(0, os.path.dirname(__file__))
import core, link, usblink
from fakemux import FakeMux, _pipe
from aiohttp import ClientSession


class FakePhone:
    """What USBBridge.swift does: join the app's connections to spare ones left by the PC."""
    def __init__(self):
        self.spare, self.cond = [], threading.Condition()
        self.servers = [socket.create_server(("127.0.0.1", p)) for p in (48621, 48622)]
        for s, fn in zip(self.servers, (self._from_pc, self._from_app)):
            threading.Thread(target=self._accept, args=(s, fn), daemon=True).start()

    def _accept(self, server, fn):
        while True:
            c, _ = server.accept()
            threading.Thread(target=fn, args=(c,), daemon=True).start()

    def _from_pc(self, c):
        with self.cond:
            self.spare.append(c)
            self.cond.notify()

    def _from_app(self, a):
        with self.cond:
            if not self.cond.wait_for(lambda: self.spare, 3):
                a.close()
                return
            t = self.spare.pop(0)
        threading.Thread(target=_pipe, args=(t, a), daemon=True).start()
        _pipe(a, t)


async def until(check, what):
    for _ in range(150):
        if check():
            return
        await asyncio.sleep(0.1)
    raise AssertionError(what)


async def main():
    core._publish = lambda room, payload: None
    mux = FakeMux()
    S = core.State()
    S.set_remote(False)
    for target in (core.serve_forever,):
        threading.Thread(target=target, args=(S,), daemon=True).start()
    await until(lambda: S.running, f"server did not start: {S.error}")
    assert S.account_begin("sam@example.com", "long password 1") == "ok"

    assert usblink.list_devices(mux.addr) == [7], "Wi-Fi devices must be ignored"
    bridge = usblink.Bridge(core.HTTPS_PORT, mux.addr)
    bridge.start()
    await until(lambda: bridge.state == "noapp", bridge.state)
    FakePhone()
    await until(lambda: bridge.state == "ok", bridge.state)

    base = "https://127.0.0.1:48622"
    key = link.derive("sam@example.com", "long password 1")[1]
    async with ClientSession() as c:
        ts, nonce = str(int(time.time())), secrets.token_hex(16)
        d = await (await c.post(base + "/link", ssl=False, json={
            "ts": ts, "nonce": nonce, "name": "iPhone", "install": "usb-test-phone",
            "proof": link.proof(key, "phone", ts, nonce)})).json()
        assert d["ok"] and d["check"] == link.proof(key, "pc", ts, nonce), d
        async with c.ws_connect(f"{base}/ws?id={d['id']}&token={d['token']}", ssl=False) as ws:
            a = await ws.receive_json(timeout=10)
            assert a["ok"] and a["user"] == "sam@example.com", a
            # many requests while the websocket stays open
            pages = await asyncio.gather(*[c.get(base + "/", ssl=False) for _ in range(20)])
            sizes = {len(await p.read()) for p in pages}
            assert len(sizes) == 1 and sizes.pop() > 5000
    mux.devices = []
    await until(lambda: bridge.state == "nophone", bridge.state)
    other = usblink.Bridge(core.HTTPS_PORT, ("127.0.0.1", 1))
    other.start()
    await until(lambda: other.state == "noapple", other.state)
    print("USB link OK")


asyncio.run(main())
os._exit(0)

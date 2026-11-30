"""Runs the real iPhone bridge (compiled for macOS) against the real PC bridge. Usage: usb_swift.py <binary>"""
import hashlib, os, socket, socketserver, subprocess, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pc"))
sys.path.insert(0, os.path.dirname(__file__))
import usblink
from fakemux import FakeMux

BLOB = os.urandom(3_000_000)


class Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        while line := self.rfile.readline():     # many requests on one connection, like the page does
            self.wfile.write(BLOB if line == b"big\n" else line)


def ask(line, want):
    with socket.create_connection(("127.0.0.1", 48622), timeout=15) as s:
        for _ in range(2):
            s.sendall(line)
            got = b""
            while len(got) < len(want):
                part = s.recv(65536)
                assert part, f"closed after {len(got)} of {len(want)} bytes"
                got += part
            assert hashlib.sha256(got).digest() == hashlib.sha256(want).digest()


def wait(bridge, state):
    for _ in range(150):
        if bridge.state == state:
            return
        time.sleep(0.1)
    raise AssertionError(f"wanted {state}, bridge is {bridge.state}")


server = Server(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
mux = FakeMux()
bridge = usblink.Bridge(server.server_address[1], mux.addr)
bridge.start()
wait(bridge, "noapp")
for attempt in ("first start", "app reopened"):
    app = subprocess.Popen([sys.argv[1]])
    try:
        wait(bridge, "ok")
        ask(b"hello\n", b"hello\n")
        ask(b"big\n", BLOB)
        with ThreadPoolExecutor(20) as pool:
            list(pool.map(lambda i: ask(b"n%d\n" % i, b"n%d\n" % i), range(40)))
        print("OK:", attempt)
    finally:
        app.kill()
        app.wait()
    wait(bridge, "noapp")

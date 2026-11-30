"""Reach the iPhone through the USB cable alone: no Wi-Fi, hotspot, mobile data or internet.

iTunes or the Apple Devices app runs a local service (usbmux) that opens connections to a port on a
plugged-in iPhone, but only from the PC to the phone. So the PC keeps a few spare connections open to
the app. When the app wants something it uses one, and the PC joins it to its own web server.
The other half is ios/PhoneLink/USBBridge.swift."""
import plistlib, socket, struct, sys, threading, time

PHONE_PORT = 48621
SPARE = 6
MUX = ("127.0.0.1", 27015) if sys.platform == "win32" else "/var/run/usbmuxd"


def _open(mux):
    s = socket.socket(socket.AF_UNIX if isinstance(mux, str) else socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(3)
    try:
        s.connect(mux)
    except OSError:
        s.close()
        raise
    return s


def _exact(s, n):
    data = b""
    while len(data) < n:
        part = s.recv(n - len(data))
        if not part:
            raise OSError("usbmux closed")
        data += part
    return data


def _ask(s, message):
    body = plistlib.dumps(dict(message, ProgName="PhoneLink", ClientVersionString="PhoneLink"))
    s.sendall(struct.pack("<IIII", 16 + len(body), 1, 8, 1) + body)
    length = struct.unpack("<IIII", _exact(s, 16))[0]
    return plistlib.loads(_exact(s, length - 16))


def list_devices(mux):
    """Ids of the iPhones plugged in by cable."""
    with _open(mux) as s:
        reply = _ask(s, {"MessageType": "ListDevices"})
    return [d["DeviceID"] for d in reply.get("DeviceList", [])
            if d.get("Properties", {}).get("ConnectionType") == "USB"]


def connect(mux, device, port):
    """A connection to that port on the iPhone, or None if the app is not open."""
    try:
        s = _open(mux)
    except OSError:
        return None
    try:
        swapped = ((port & 0xFF) << 8) | (port >> 8)          # usbmux wants network byte order
        reply = _ask(s, {"MessageType": "Connect", "DeviceID": device, "PortNumber": swapped})
        if reply.get("Number") == 0:
            s.settimeout(None)
            return s
    except Exception:
        pass
    s.close()
    return None


def _pipe(source, target):
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            target.sendall(data)
    except OSError:
        pass
    for s in (source, target):          # wakes the other direction too
        try:
            s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


class Bridge:
    """state: noapple (Apple software missing), nophone, noapp (app not open), ok"""

    def __init__(self, server_port, mux=MUX):
        self.port, self.mux = server_port, mux
        self.state = "nophone"
        self.spare = {}                 # device id -> unused connections
        self.lock = threading.Lock()

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def _count(self, device, change=0):
        with self.lock:
            self.spare[device] = self.spare.get(device, 0) + change
            return self.spare[device]

    def _run(self):
        devices, listed = [], 0
        while True:
            try:
                if time.time() - listed > 2:
                    devices, listed = list_devices(self.mux), time.time()
                for device in devices:
                    while self._count(device) < SPARE:
                        s = connect(self.mux, device, PHONE_PORT)
                        if s is None:
                            break
                        self._count(device, 1)
                        threading.Thread(target=self._serve, args=(device, s), daemon=True).start()
                if not devices:
                    self.state = "nophone"
                else:
                    self.state = "ok" if any(self._count(d) for d in devices) else "noapp"
            except Exception:
                self.state, listed = "noapple", 0
                time.sleep(2)
            time.sleep(0.3 if self.state == "ok" else 1)

    def _serve(self, device, phone):
        """Wait until the app uses this connection, then join it to the web server."""
        try:
            first = phone.recv(65536)
        except OSError:
            first = b""
        self._count(device, -1)
        if not first:
            phone.close()
            return
        try:
            server = socket.create_connection(("127.0.0.1", self.port), timeout=5)
            server.settimeout(None)
            server.sendall(first)
        except OSError:
            phone.close()
            return
        back = threading.Thread(target=_pipe, args=(server, phone), daemon=True)
        back.start()
        _pipe(phone, server)
        back.join()
        phone.close()
        server.close()

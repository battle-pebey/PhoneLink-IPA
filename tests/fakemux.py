"""Stands in for Apple's usbmux service: the "iPhone" is this computer's own loopback ports."""
import plistlib, socket, struct, threading


def _pipe(a, b):
    try:
        while True:
            data = a.recv(65536)
            if not data:
                break
            b.sendall(data)
    except OSError:
        pass
    for s in (a, b):
        try:
            s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


class FakeMux:
    def __init__(self):
        self.devices = [7]
        self.server = socket.create_server(("127.0.0.1", 0))
        self.addr = self.server.getsockname()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            s, _ = self.server.accept()
            threading.Thread(target=self._client, args=(s,), daemon=True).start()

    def _client(self, s):
        try:
            head = s.recv(16, socket.MSG_WAITALL)
            length = struct.unpack("<IIII", head)[0]
            msg = plistlib.loads(s.recv(length - 16, socket.MSG_WAITALL))

            def reply(d):
                body = plistlib.dumps(d)
                s.sendall(struct.pack("<IIII", 16 + len(body), 1, 8, 1) + body)

            if msg["MessageType"] == "ListDevices":
                reply({"DeviceList": [{"DeviceID": i, "Properties": {"ConnectionType": "USB"}} for i in self.devices]
                                     + [{"DeviceID": 99, "Properties": {"ConnectionType": "Network"}}]})
                s.close()
                return
            assert msg["MessageType"] == "Connect" and msg["DeviceID"] in self.devices
            port = socket.ntohs(msg["PortNumber"])
            try:
                phone = socket.create_connection(("127.0.0.1", port), timeout=2)
                phone.settimeout(None)
            except OSError:
                reply({"MessageType": "Result", "Number": 3})
                s.close()
                return
            reply({"MessageType": "Result", "Number": 0})
            threading.Thread(target=_pipe, args=(phone, s), daemon=True).start()
            _pipe(s, phone)
        except Exception:
            s.close()

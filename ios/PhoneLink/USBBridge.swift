import Foundation
import Network

/// Talk to the PC through the USB cable alone (the other half is pc/usblink.py).
/// The PC can connect to this app over the cable, but not the other way round. So the PC leaves spare
/// connections on `tunnelPort`, the app talks to `localPort` on itself, and the two are joined.
/// Both ports only accept connections from the phone itself, which is also how the cable arrives.
final class USBBridge {
    static let shared = USBBridge()
    static let tunnelPort: UInt16 = 48621
    static let localPort: UInt16 = 48622
    static let url = URL(string: "https://127.0.0.1:48622")!

    private final class Link {
        let c: NWConnection
        var other: Link?
        var closed = false
        init(_ c: NWConnection) { self.c = c }
    }

    private let queue = DispatchQueue(label: "phonelink.usb")
    private var running = false
    private var listeners: [UInt16: NWListener] = [:]
    private var links: [ObjectIdentifier: Link] = [:]
    private var spare: [Link] = []     // from the PC, not used yet
    private var waiting: [Link] = []   // from this app, waiting for one

    /// True when a PC on the cable is ready.
    var attached: Bool { queue.sync { !spare.isEmpty } }

    func start() {
        queue.async {
            self.running = true
            self.listen(Self.tunnelPort)
            self.listen(Self.localPort)
        }
    }

    func stop() {
        queue.async {
            self.running = false
            self.listeners.values.forEach { $0.cancel() }
            self.listeners = [:]
            Array(self.links.values).forEach { self.close($0) }
        }
    }

    private func listen(_ port: UInt16) {
        guard running, listeners[port] == nil, let number = NWEndpoint.Port(rawValue: port) else { return }
        let p = NWParameters.tcp
        p.requiredInterfaceType = .loopback
        p.allowLocalEndpointReuse = true
        guard let l = try? NWListener(using: p, on: number) else { return retry(port) }
        l.newConnectionHandler = { [weak self] c in
            guard let self, Self.isLocal(c.endpoint) else { c.cancel(); return }
            if port == Self.tunnelPort { self.fromPC(c) } else { self.fromApp(c) }
        }
        l.stateUpdateHandler = { [weak self, weak l] state in
            guard case .failed = state, let self, let l, self.listeners[port] === l else { return }
            l.cancel()
            self.listeners[port] = nil
            self.retry(port)
        }
        listeners[port] = l
        l.start(queue: queue)
    }

    private func retry(_ port: UInt16) {
        queue.asyncAfter(deadline: .now() + 1) { self.listen(port) }
    }

    private static func isLocal(_ e: NWEndpoint) -> Bool {
        guard case let .hostPort(host, _) = e else { return false }
        let s = "\(host)"
        return s.hasPrefix("127.") || s.hasPrefix("::1") || s.hasPrefix("::ffff:127.")
    }

    private func add(_ c: NWConnection) -> Link {
        let link = Link(c)
        links[ObjectIdentifier(link)] = link
        c.stateUpdateHandler = { [weak self, weak link] state in
            if case .failed = state, let link { self?.close(link) }
        }
        c.start(queue: queue)
        return link
    }

    private func fromPC(_ c: NWConnection) {
        let tunnel = add(c)
        if waiting.isEmpty { spare.append(tunnel) } else { join(tunnel, waiting.removeFirst()) }
        read(tunnel)    // the PC says nothing until asked, so this also notices an unplugged cable
    }

    private func fromApp(_ c: NWConnection) {
        let app = add(c)
        if spare.isEmpty {
            waiting.append(app)
            queue.asyncAfter(deadline: .now() + 3) { if app.other == nil { self.close(app) } }
        } else {
            let tunnel = spare.removeFirst()
            join(tunnel, app)
        }
    }

    private func join(_ tunnel: Link, _ app: Link) {
        tunnel.other = app
        app.other = tunnel
        read(app)
    }

    private func read(_ link: Link) {
        link.c.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [weak self] data, _, done, error in
            guard let self, !link.closed else { return }
            let end = done || error != nil
            if let data, !data.isEmpty, let to = link.other {
                to.c.send(content: data, completion: .contentProcessed { [weak self] failed in
                    if end || failed != nil { self?.close(link) } else { self?.read(link) }
                })
            } else if end {
                self.close(link)
            } else {
                self.read(link)
            }
        }
    }

    private func close(_ link: Link) {
        guard !link.closed else { return }
        link.closed = true
        link.c.cancel()
        links[ObjectIdentifier(link)] = nil
        spare.removeAll { $0 === link }
        waiting.removeAll { $0 === link }
        let other = link.other
        link.other = nil
        if let other { close(other) }
    }
}

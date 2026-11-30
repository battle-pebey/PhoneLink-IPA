import SwiftUI
import WebKit
import CoreMotion
import UIKit
import AVFoundation

// MARK: - Look

extension Color {
    static let plBg    = Color(red: 0.059, green: 0.059, blue: 0.055)
    static let plInk   = Color(red: 0.914, green: 0.902, blue: 0.863)
    static let plDim   = Color(red: 0.541, green: 0.525, blue: 0.478)
    static let plAmber = Color(red: 1.0, green: 0.69, blue: 0.0)
    static let plLine  = Color(red: 0.18, green: 0.18, blue: 0.16)
}

func mono(_ size: CGFloat, _ weight: Font.Weight = .regular) -> Font {
    .system(size: size, weight: weight, design: .monospaced)
}

// MARK: - Saved state

enum Store {
    private static let d = UserDefaults.standard
    static var room: String {
        get { d.string(forKey: "room") ?? "" }
        set { d.set(newValue, forKey: "room") }
    }
    static var pendingCode: String {
        get { d.string(forKey: "pendingCode") ?? "" }
        set { d.set(newValue, forKey: "pendingCode") }
    }
    /// The signed-in account. Only the derived keys are kept, never the password.
    static var email: String {
        get { d.string(forKey: "email") ?? "" }
        set { d.set(newValue, forKey: "email") }
    }
    static var accountRoom: String {
        get { d.string(forKey: "accountRoom") ?? "" }
        set { d.set(newValue, forKey: "accountRoom") }
    }
    static var accountKey: String {
        get { d.string(forKey: "accountKey") ?? "" }
        set { d.set(newValue, forKey: "accountKey") }
    }
    static var signedIn: Bool { !accountRoom.isEmpty && !accountKey.isEmpty }
    /// So the PC lists this phone once, however often it signs in again.
    static var install: String {
        if let s = d.string(forKey: "install") { return s }
        let s = UUID().uuidString
        d.set(s, forKey: "install")
        return s
    }
    static func clearAccount() { email = ""; accountRoom = ""; accountKey = "" }
    /// {"id":"...","token":"..."} given to this phone when it paired
    static var dev: String? {
        get { d.string(forKey: "dev") }
        set { d.set(newValue, forKey: "dev") }
    }
}

// MARK: - Finding the PC (no IP address needed)

func isPrivateHost(_ h: String) -> Bool {
    let p = h.split(separator: ".").compactMap { Int($0) }
    guard p.count == 4 else { return false }
    return p[0] == 10 || (p[0] == 192 && p[1] == 168) || (p[0] == 172 && (16...31).contains(p[1])) || (p[0] == 169 && p[1] == 254)
}

/// Accepts the PC's self-made certificate, but only for a private home-network address.
final class LANTrust: NSObject, URLSessionDelegate {
    func urlSession(_ s: URLSession, didReceive ch: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        let ps = ch.protectionSpace
        if ps.authenticationMethod == NSURLAuthenticationMethodServerTrust, let t = ps.serverTrust, isPrivateHost(ps.host) {
            completionHandler(.useCredential, URLCredential(trust: t))
        } else {
            completionHandler(.performDefaultHandling, nil)
        }
    }
}

struct Endpoints: Decodable { let wan: String?; let lan: String? }

enum Finder {
    /// The PC posts "where I am right now" to a private topic named after the secret room id.
    static func endpoints(room: String) async -> Endpoints? {
        guard let url = URL(string: "https://ntfy.sh/pl-\(room)/json?poll=1&since=all") else { return nil }
        var req = URLRequest(url: url)
        req.timeoutInterval = 8
        guard let (data, _) = try? await URLSession.shared.data(for: req),
              let text = String(data: data, encoding: .utf8) else { return nil }
        var last: Endpoints?
        for line in text.split(separator: "\n") {
            guard let o = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any],
                  (o["event"] as? String) == "message",
                  let m = o["message"] as? String,
                  let e = try? JSONDecoder().decode(Endpoints.self, from: Data(m.utf8)) else { continue }
            last = e
        }
        return last
    }

    static func reachable(_ base: URL) async -> Bool {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 1.8
        let s = URLSession(configuration: cfg, delegate: LANTrust(), delegateQueue: nil)
        guard let u = URL(string: "/ping", relativeTo: base)?.absoluteURL else { return false }
        do {
            let (_, r) = try await s.data(from: u)
            return (r as? HTTPURLResponse)?.statusCode == 200
        } catch { return false }
    }

    /// With Personal Hotspot on, this phone is 172.20.10.1.
    static var hotspotOn: Bool {
        var list: UnsafeMutablePointer<ifaddrs>?
        guard getifaddrs(&list) == 0 else { return false }
        defer { freeifaddrs(list) }
        var item = list
        while let i = item {
            if let a = i.pointee.ifa_addr, a.pointee.sa_family == UInt8(AF_INET) {
                var host = [CChar](repeating: 0, count: Int(NI_MAXHOST))
                if getnameinfo(a, socklen_t(a.pointee.sa_len), &host, socklen_t(host.count), nil, 0, NI_NUMERICHOST) == 0,
                   String(cString: host) == "172.20.10.1" { return true }
            }
            item = i.pointee.ifa_next
        }
        return false
    }

    /// A PC plugged in by USB (no Wi-Fi or internet needed) gets one of the addresses 172.20.10.2-14.
    static func overCable() async -> URL? {
        guard hotspotOn else { return nil }
        return await withTaskGroup(of: URL?.self) { group in
            for n in 2...14 {
                group.addTask {
                    guard let u = URL(string: "https://172.20.10.\(n):8443"), await reachable(u) else { return nil }
                    return u
                }
            }
            for await found in group {
                if let found {
                    group.cancelAll()
                    return found
                }
            }
            return nil
        }
    }

    /// Cable first, then the home Wi-Fi address (fast), then the internet address (works anywhere).
    static func find(room: String) async -> URL? {
        if let u = await overCable() { return u }
        guard let e = await endpoints(room: room) else { return nil }
        if let l = e.lan, let u = URL(string: l), await reachable(u) { return u }
        if let w = e.wan, !w.isEmpty, let u = URL(string: w), await reachable(u) { return u }
        return nil
    }

    enum LinkResult { case ok(String), refused(String), unreachable }

    /// Prove to the PC that this phone is signed in to the same account, and check the PC is too.
    static func link(_ base: URL, key: String) async -> LinkResult {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = 10
        let s = URLSession(configuration: cfg, delegate: LANTrust(), delegateQueue: nil)
        guard let u = URL(string: "/link", relativeTo: base)?.absoluteURL else { return .unreachable }
        let ts = String(Int(Date().timeIntervalSince1970))
        let nonce = UUID().uuidString
        let name = await MainActor.run { UIDevice.current.model }
        let body = ["ts": ts, "nonce": nonce, "name": name, "install": Store.install,
                    "proof": AccountKeys.proof(key: key, side: "phone", ts: ts, nonce: nonce)]
        var req = URLRequest(url: u)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try? JSONSerialization.data(withJSONObject: body)
        guard let (data, _) = try? await s.data(for: req),
              let o = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return .unreachable }
        guard o["ok"] as? Bool == true else { return .refused(o["why"] as? String ?? "") }
        guard let id = o["id"] as? String, let token = o["token"] as? String,
              o["check"] as? String == AccountKeys.proof(key: key, side: "pc", ts: ts, nonce: nonce),
              let dev = try? JSONSerialization.data(withJSONObject: ["id": id, "token": token, "linked": true]),
              let text = String(data: dev, encoding: .utf8) else { return .refused("nomatch") }
        return .ok(text)
    }

    static func pageURL(_ base: URL) -> URL {
        var c = URLComponents(url: base, resolvingAgainstBaseURL: false)!
        c.path = "/"
        if Store.dev == nil, !Store.pendingCode.isEmpty {
            c.queryItems = [URLQueryItem(name: "code", value: Store.pendingCode),
                            URLQueryItem(name: "name", value: UIDevice.current.model)]
        }
        return c.url ?? base
    }
}

// MARK: - App model

@MainActor
final class Model: ObservableObject {
    enum Phase: Equatable { case signIn, scan, finding, web(URL), failed(String) }
    @Published var phase: Phase
    @Published var busy = false
    @Published var note = ""
    /// Raised on every change of plan, so a slow, older search cannot overwrite a newer one.
    private var turn = 0

    private var known: Bool { Store.signedIn || !Store.room.isEmpty }

    init() { phase = Store.signedIn || !Store.room.isEmpty ? .finding : .signIn }

    func start() { if known { connect() } }

    private enum Found { case page(URL), problem(String), stale }

    private func locate() async -> Found {
        let mine = turn
        let account = Store.signedIn
        let base = await Finder.find(room: account ? Store.accountRoom : Store.room)
        guard mine == turn else { return .stale }
        guard let base else {
            let cable = " No Wi-Fi? Plug into the PC and turn on Personal Hotspot."
            return .problem((account
                ? "Can't find your PC. It must be on, with PhoneLink open and signed in to \(Store.email) with the same password."
                : "Can't find your PC. Make sure PhoneLink is open on it.") + cable)
        }
        if account, Store.dev == nil {
            let result = await Finder.link(base, key: Store.accountKey)
            guard mine == turn else { return .stale }
            switch result {
            case .ok(let dev): Store.dev = dev
            case .unreachable: return .problem("Found your PC but could not reach it.")
            case .refused(let why):
                switch why {
                case "blocked": return .problem("This phone or account is blocked on the PC.")
                case "clock": return .problem("The clocks on the phone and PC differ. Set both to automatic time.")
                case "locked": return .problem("Too many tries. Wait a minute.")
                default: return .problem("The PC is not signed in to \(Store.email) with the same password.")
                }
            }
        }
        return .page(Finder.pageURL(base))
    }

    func connect() {
        turn += 1
        phase = .finding
        Task {
            switch await locate() {
            case .page(let url): phase = .web(url)
            case .problem(let why): phase = .failed(why)
            case .stale: break
            }
        }
    }

    /// While "PC not found" is showing, keep looking so it connects as soon as the PC is on.
    func retryQuietly() async {
        guard case .failed = phase else { return }
        if case .page(let url) = await locate(), case .failed = phase { phase = .web(url) }
    }

    /// If the PC moved (a restart or a new network gives a new address), find it again.
    func recheck() {
        guard case .web(let url) = phase else { return }
        Task {
            // just plugged in: move to the cable, which is faster and uses no mobile data
            if url.host?.hasPrefix("172.20.10.") != true, await Finder.overCable() != nil {
                if phase == .web(url) { connect() }
                return
            }
            if await Finder.reachable(url) { return }
            if await Finder.reachable(url) { return }   // one slow reply is not enough to reload
            if phase == .web(url) { connect() }
        }
    }

    func pageFailed() {
        turn += 1
        phase = .failed("The connection to your PC dropped.")
    }

    /// The PC no longer knows this phone: with an account, simply sign in to it again.
    func deviceRejected() {
        Store.dev = nil
        if Store.signedIn { connect() }
    }

    func signIn(email: String, password: String) {
        let email = AccountKeys.clean(email)
        guard email.range(of: "^[a-z0-9._%+-]+@[a-z0-9-]+(\\.[a-z0-9-]+)+$", options: .regularExpression) != nil
        else { note = "Enter a real email address."; return }
        guard password.count >= 8 else { note = "The password has at least 8 characters."; return }
        busy = true; note = ""
        Task {
            let keys = await Task.detached(priority: .userInitiated) {
                AccountKeys.derive(email: email, password: password)
            }.value
            busy = false
            guard let keys else { note = "Could not sign in."; return }
            Store.room = ""; Store.dev = nil; Store.pendingCode = ""
            Store.email = email; Store.accountRoom = keys.room; Store.accountKey = keys.key
            connect()
        }
    }

    /// phonelink://pair?room=...&code=...   (from the PC's QR code)
    func handleLink(_ url: URL) {
        guard url.scheme == "phonelink",
              let c = URLComponents(url: url, resolvingAgainstBaseURL: false),
              let room = c.queryItems?.first(where: { $0.name == "room" })?.value, !room.isEmpty else { return }
        Store.clearAccount()
        Store.room = room
        Store.pendingCode = c.queryItems?.first(where: { $0.name == "code" })?.value ?? ""
        Store.dev = nil
        connect()
    }

    func scanned(_ s: String) { if let u = URL(string: s) { handleLink(u) } }

    func scan() { turn += 1; phase = .scan }

    func signOut() {
        turn += 1
        Store.clearAccount()
        Store.room = ""; Store.dev = nil; Store.pendingCode = ""
        note = ""
        phase = .signIn
    }
}

/// The app is landscape, except while the TV remote asks for portrait.
final class Orientation: NSObject, UIApplicationDelegate {
    static var mask: UIInterfaceOrientationMask = .landscape

    func application(_ application: UIApplication, supportedInterfaceOrientationsFor window: UIWindow?) -> UIInterfaceOrientationMask {
        Orientation.mask
    }

    static func set(portrait: Bool) {
        mask = portrait ? .portrait : .landscape
        for case let scene as UIWindowScene in UIApplication.shared.connectedScenes {
            scene.windows.first?.rootViewController?.setNeedsUpdateOfSupportedInterfaceOrientations()
            scene.requestGeometryUpdate(.iOS(interfaceOrientations: mask)) { _ in }
        }
    }
}

@main
struct PhoneLinkApp: App {
    @UIApplicationDelegateAdaptor(Orientation.self) private var orientation
    @StateObject private var model = Model()
    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(model)
                .preferredColorScheme(.dark)
                .statusBarHidden(true)
                .persistentSystemOverlays(.hidden)
        }
    }
}

// MARK: - Screens

struct RootView: View {
    @EnvironmentObject var m: Model
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        ZStack {
            Color.plBg.ignoresSafeArea()
            switch m.phase {
            case .signIn:
                SignInScreen()
            case .scan:
                ScanScreen()
            case .finding:
                MessageScreen(tag: "LINKING", title: "Looking for your PC", detail: "Checking home Wi-Fi, then the internet.", spinner: true, retry: false)
            case .failed(let msg):
                MessageScreen(tag: "NO LINK", title: "PC not found", detail: msg, spinner: false, retry: true)
            case .web(let url):
                PhoneLinkWeb(url: url, model: m)
                    .id(url)
                    .ignoresSafeArea()
            }
        }
        .onAppear {
            UIApplication.shared.isIdleTimerDisabled = true   // screen stays on while driving
            m.start()
        }
        .onOpenURL { m.handleLink($0) }
        .onChange(of: scenePhase) { p in
            if p == .active { m.recheck() }
        }
    }
}

struct MessageScreen: View {
    @EnvironmentObject var m: Model
    let tag: String, title: String, detail: String, spinner: Bool, retry: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(tag).font(mono(11, .bold)).foregroundColor(.plAmber).tracking(1.5)
            Text(title).font(.system(size: 26, weight: .bold)).foregroundColor(.plInk)
            Text(detail).font(.system(size: 14)).foregroundColor(.plDim).fixedSize(horizontal: false, vertical: true)
            if spinner { ProgressView().tint(.plAmber).padding(.top, 6) }
            if retry {
                HStack(spacing: 10) {
                    Button { m.connect() } label: {
                        Text("RETRY").font(mono(13, .bold)).tracking(1.5).padding(.horizontal, 22).padding(.vertical, 12)
                            .background(Color.plAmber).foregroundColor(.black).cornerRadius(5)
                    }
                    Button { m.signOut() } label: {
                        Text(Store.signedIn ? "SIGN OUT" : "SIGN IN / NEW QR").font(mono(13, .bold)).tracking(1.5).padding(.horizontal, 18).padding(.vertical, 12)
                            .overlay(RoundedRectangle(cornerRadius: 5).stroke(Color.plLine)).foregroundColor(.plInk)
                    }
                }.padding(.top, 8)
            }
        }
        .frame(maxWidth: 420, alignment: .leading)
        .padding(30)
        .task {
            while retry && !Task.isCancelled {
                try? await Task.sleep(nanoseconds: 6_000_000_000)
                if !Task.isCancelled { await m.retryQuietly() }
            }
        }
    }
}

struct SignInScreen: View {
    @EnvironmentObject var m: Model
    @State private var email = ""
    @State private var password = ""
    @State private var show = false

    private func submit() { if !m.busy { m.signIn(email: email, password: password) } }

    private func box<V: View>(_ v: V) -> some View {
        v.font(.system(size: 16)).foregroundColor(.plInk).padding(11)
            .overlay(RoundedRectangle(cornerRadius: 5).stroke(Color.plLine))
    }

    var body: some View {
        ScrollView {
            HStack(alignment: .top, spacing: 26) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("PHONELINK").font(mono(11, .bold)).foregroundColor(.plAmber).tracking(1.5)
                    Text("Sign in").font(.system(size: 26, weight: .bold)).foregroundColor(.plInk)
                    Text("Use the same email and password as in PhoneLink on your PC. You stay signed in, and the phone connects whenever the PC is on.")
                        .font(.system(size: 13)).foregroundColor(.plDim).fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxWidth: 260, alignment: .leading)
                VStack(alignment: .leading, spacing: 8) {
                    box(TextField("Email", text: $email)
                        .textContentType(.username).keyboardType(.emailAddress)
                        .textInputAutocapitalization(.never).autocorrectionDisabled())
                    HStack(spacing: 8) {
                        box(Group {
                            if show { TextField("Password (8+)", text: $password) }
                            else { SecureField("Password (8+)", text: $password) }
                        }
                        .textContentType(.password).textInputAutocapitalization(.never).autocorrectionDisabled()
                        .onSubmit { submit() })
                        Button(show ? "HIDE" : "SHOW") { show.toggle() }.font(mono(11, .bold)).foregroundColor(.plDim)
                    }
                    Button { submit() } label: {
                        Text(m.busy ? "SIGNING IN..." : "SIGN IN").font(mono(13, .bold)).tracking(1.5)
                            .frame(maxWidth: .infinity).padding(.vertical, 12)
                            .background(Color.plAmber).foregroundColor(.black).cornerRadius(5)
                    }.disabled(m.busy)
                    if !m.note.isEmpty { Text(m.note).font(.system(size: 13)).foregroundColor(.plAmber) }
                    Button("Scan the QR code instead") { m.scan() }
                        .font(.system(size: 13)).foregroundColor(.plDim).padding(.top, 4)
                }
                .frame(maxWidth: 340)
            }
            .padding(.horizontal, 30).padding(.vertical, 24)
            .frame(maxWidth: .infinity)
        }
    }
}

struct ScanScreen: View {
    @EnvironmentObject var m: Model

    var body: some View {
        HStack(spacing: 24) {
            VStack(alignment: .leading, spacing: 10) {
                Text("PHONELINK").font(mono(11, .bold)).foregroundColor(.plAmber).tracking(1.5)
                Text("Scan the code on your PC").font(.system(size: 26, weight: .bold)).foregroundColor(.plInk)
                Text("Open PhoneLink on your PC, make sure Pairing is on, and point the camera at the square code. No address to type, and it works on any network.")
                    .font(.system(size: 14)).foregroundColor(.plDim).fixedSize(horizontal: false, vertical: true)
                Button("Back to sign in") { m.signOut() }.font(.system(size: 13)).foregroundColor(.plAmber).padding(.top, 6)
            }
            .frame(maxWidth: 340, alignment: .leading)
            ZStack {
                ScannerView { m.scanned($0) }
                    .clipShape(RoundedRectangle(cornerRadius: 6))
                RoundedRectangle(cornerRadius: 6).stroke(Color.plLine, lineWidth: 1)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .padding(.horizontal, 30).padding(.vertical, 18)
    }
}

// MARK: - QR scanner

struct ScannerView: UIViewControllerRepresentable {
    var onCode: (String) -> Void
    func makeUIViewController(context: Context) -> ScannerVC { let v = ScannerVC(); v.onCode = onCode; return v }
    func updateUIViewController(_ vc: ScannerVC, context: Context) {}
}

final class ScannerVC: UIViewController, AVCaptureMetadataOutputObjectsDelegate {
    var onCode: ((String) -> Void)?
    private let session = AVCaptureSession()
    private var preview: AVCaptureVideoPreviewLayer?
    private var done = false

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black
        guard let dev = AVCaptureDevice.default(for: .video),
              let input = try? AVCaptureDeviceInput(device: dev), session.canAddInput(input) else { return }
        session.addInput(input)
        let out = AVCaptureMetadataOutput()
        guard session.canAddOutput(out) else { return }
        session.addOutput(out)
        out.setMetadataObjectsDelegate(self, queue: .main)
        out.metadataObjectTypes = [.qr]
        let p = AVCaptureVideoPreviewLayer(session: session)
        p.videoGravity = .resizeAspectFill
        view.layer.addSublayer(p)
        preview = p
    }

    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in self?.session.startRunning() }
    }

    override func viewWillDisappear(_ animated: Bool) {
        super.viewWillDisappear(animated)
        session.stopRunning()
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        preview?.frame = view.bounds
        if let c = preview?.connection, c.isVideoOrientationSupported,
           let io = view.window?.windowScene?.interfaceOrientation,
           let o = AVCaptureVideoOrientation(rawValue: io.rawValue) { c.videoOrientation = o }
    }

    func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput objs: [AVMetadataObject], from c: AVCaptureConnection) {
        guard !done, let s = (objs.first as? AVMetadataMachineReadableCodeObject)?.stringValue,
              s.hasPrefix("phonelink://") else { return }
        done = true
        UIImpactFeedbackGenerator(style: .medium).impactOccurred()
        session.stopRunning()
        onCode?(s)
    }
}

// MARK: - The PhoneLink page, inside the app

struct PhoneLinkWeb: UIViewRepresentable {
    let url: URL
    let model: Model

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> WKWebView {
        let cfg = WKWebViewConfiguration()
        let uc = WKUserContentController()
        for n in ["haptic", "changePC", "saveDev", "clearDev", "orient", "signOut", "lost"] { uc.add(context.coordinator, name: n) }
        // hand the saved pairing to the page before it runs (the address changes, the pairing doesn't)
        uc.addUserScript(Self.devScript())
        cfg.userContentController = uc
        let web = WKWebView(frame: .zero, configuration: cfg)
        web.isOpaque = false
        web.backgroundColor = .clear
        web.scrollView.isScrollEnabled = false
        web.scrollView.bounces = false
        web.scrollView.contentInsetAdjustmentBehavior = .never
        web.navigationDelegate = context.coordinator
        context.coordinator.web = web
        context.coordinator.startMotion()
        web.load(URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 15))
        return web
    }

    static func devScript() -> WKUserScript {
        WKUserScript(source: "window.__PL_DEV=\(Store.dev ?? "null");",
                     injectionTime: .atDocumentStart, forMainFrameOnly: true)
    }

    func updateUIView(_ web: WKWebView, context: Context) {}

    static func dismantleUIView(_ web: WKWebView, coordinator: Coordinator) {
        coordinator.stopMotion()
        Orientation.set(portrait: false)
        web.configuration.userContentController.removeAllScriptMessageHandlers()
    }

    final class Coordinator: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
        var parent: PhoneLinkWeb
        weak var web: WKWebView?
        private let motion = CMMotionManager()
        private let light = UIImpactFeedbackGenerator(style: .light)
        private let heavy = UIImpactFeedbackGenerator(style: .heavy)

        init(_ parent: PhoneLinkWeb) {
            self.parent = parent
            light.prepare(); heavy.prepare()
        }

        func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
            switch m.name {
            case "haptic":
                if (m.body as? String) == "heavy" { heavy.impactOccurred(); heavy.prepare() }
                else { light.impactOccurred(); light.prepare() }
            case "saveDev":
                if let s = m.body as? String, let d = s.data(using: .utf8),
                   (try? JSONSerialization.jsonObject(with: d)) != nil {
                    Store.dev = s
                    Store.pendingCode = ""
                    c.removeAllUserScripts()            // a reloaded page must get the new pairing
                    c.addUserScript(PhoneLinkWeb.devScript())
                }
            case "clearDev":
                c.removeAllUserScripts()
                Task { @MainActor in self.parent.model.deviceRejected() }
            case "changePC", "signOut":
                Task { @MainActor in self.parent.model.signOut() }
            case "lost":
                Task { @MainActor in self.parent.model.recheck() }
            case "orient":
                let portrait = (m.body as? String) == "portrait"
                DispatchQueue.main.async { Orientation.set(portrait: portrait) }
            default: break
            }
        }

        func startMotion() {
            guard motion.isDeviceMotionAvailable else { return }
            motion.deviceMotionUpdateInterval = 1.0 / 60.0
            motion.startDeviceMotionUpdates(to: .main) { [weak self] d, _ in
                guard let g = d?.gravity else { return }
                self?.web?.evaluateJavaScript("window.plMotion&&plMotion(\(g.x),\(g.y))", completionHandler: nil)
            }
        }
        func stopMotion() { motion.stopDeviceMotionUpdates() }

        // iOS can shut the page down to save memory; reload instead of leaving a blank screen.
        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
            webView.load(URLRequest(url: parent.url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 15))
        }

        func webView(_ webView: WKWebView, didReceive challenge: URLAuthenticationChallenge,
                     completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
            let ps = challenge.protectionSpace
            if ps.authenticationMethod == NSURLAuthenticationMethodServerTrust,
               let trust = ps.serverTrust, ps.host == parent.url.host, isPrivateHost(ps.host) {
                completionHandler(.useCredential, URLCredential(trust: trust))
            } else {
                completionHandler(.performDefaultHandling, nil)
            }
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            Task { @MainActor in self.parent.model.pageFailed() }
        }
    }
}

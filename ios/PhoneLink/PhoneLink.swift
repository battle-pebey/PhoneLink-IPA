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

    /// Home Wi-Fi address first (fast), internet address second (works anywhere).
    static func find(room: String) async -> URL? {
        guard let e = await endpoints(room: room) else { return nil }
        if let l = e.lan, let u = URL(string: l), await reachable(u) { return u }
        if let w = e.wan, !w.isEmpty, let u = URL(string: w), await reachable(u) { return u }
        return nil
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
    enum Phase: Equatable { case scan, finding, web(URL), failed(String) }
    @Published var phase: Phase

    init() { phase = Store.room.isEmpty ? .scan : .finding }

    func start() { if !Store.room.isEmpty { connect() } }

    func connect() {
        phase = .finding
        let room = Store.room
        Task {
            if let base = await Finder.find(room: room) { phase = .web(Finder.pageURL(base)) }
            else { phase = .failed("Can't find your PC. Make sure PhoneLink is open on it and it has internet.") }
        }
    }

    /// Coming back to the app: if the PC moved (restart gives a new internet address), find it again.
    func recheck() {
        guard case .web(let url) = phase else { return }
        Task {
            if await Finder.reachable(url) { return }
            if await Finder.reachable(url) { return }   // one slow reply is not enough to reload
            if phase == .web(url) { connect() }
        }
    }

    /// phonelink://pair?room=...&code=...   (from the PC's QR code)
    func handleLink(_ url: URL) {
        guard url.scheme == "phonelink",
              let c = URLComponents(url: url, resolvingAgainstBaseURL: false),
              let room = c.queryItems?.first(where: { $0.name == "room" })?.value, !room.isEmpty else { return }
        Store.room = room
        Store.pendingCode = c.queryItems?.first(where: { $0.name == "code" })?.value ?? ""
        Store.dev = nil
        connect()
    }

    func scanned(_ s: String) { if let u = URL(string: s) { handleLink(u) } }

    func forget() {
        Store.room = ""; Store.dev = nil; Store.pendingCode = ""
        phase = .scan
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
            case .scan:
                ScanScreen()
            case .finding:
                MessageScreen(tag: "LINKING", title: "Looking for your PC", detail: "Checking home Wi-Fi, then the internet.", spinner: true, retry: false)
            case .failed(let msg):
                MessageScreen(tag: "NO LINK", title: "PC not found", detail: msg, spinner: false, retry: true)
            case .web(let url):
                PhoneLinkWeb(url: url, onForget: { m.forget() })
                    .id(url)
                    .ignoresSafeArea()
            }
        }
        .onAppear {
            UIApplication.shared.isIdleTimerDisabled = true   // screen stays on while driving
            m.start()
        }
        .onOpenURL { m.handleLink($0) }
        .onChange(of: scenePhase) { p in if p == .active { m.recheck() } }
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
                    Button { m.forget() } label: {
                        Text("SCAN A NEW QR").font(mono(13, .bold)).tracking(1.5).padding(.horizontal, 18).padding(.vertical, 12)
                            .overlay(RoundedRectangle(cornerRadius: 5).stroke(Color.plLine)).foregroundColor(.plInk)
                    }
                }.padding(.top, 8)
            }
        }
        .frame(maxWidth: 420, alignment: .leading)
        .padding(30)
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
    var onForget: () -> Void

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> WKWebView {
        let cfg = WKWebViewConfiguration()
        let uc = WKUserContentController()
        for n in ["haptic", "changePC", "saveDev", "clearDev", "orient", "openURL"] { uc.add(context.coordinator, name: n) }
        // hand the saved pairing to the page before it runs (the address changes, the pairing doesn't)
        uc.addUserScript(WKUserScript(source: "window.__PL_DEV=\(Store.dev ?? "null");",
                                      injectionTime: .atDocumentStart, forMainFrameOnly: true))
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
                }
            case "clearDev":
                Store.dev = nil
            case "changePC":
                DispatchQueue.main.async { self.parent.onForget() }
            case "orient":
                let portrait = (m.body as? String) == "portrait"
                DispatchQueue.main.async { Orientation.set(portrait: portrait) }
            case "openURL":
                // only Google's own sign-in pages may be opened
                if let s = m.body as? String, let u = URL(string: s), u.scheme == "https",
                   let h = u.host, h == "google.com" || h.hasSuffix(".google.com") {
                    DispatchQueue.main.async { UIApplication.shared.open(u) }
                }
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
            let html = """
            <body style="background:#0f0f0e;color:#e9e6dc;font-family:-apple-system;padding:40px 30px">
            <div style="font:700 11px ui-monospace,Menlo;letter-spacing:.15em;color:#ffb000">NO LINK</div>
            <h2 style="margin:8px 0">Connection dropped</h2>
            <p style="color:#8a867a">Check that PhoneLink is running on your PC and that it has internet.</p>
            <button style="font:700 13px ui-monospace,Menlo;letter-spacing:.12em;padding:13px 22px;border:0;border-radius:5px;background:#ffb000;color:#000" onclick="webkit.messageHandlers.changePC.postMessage(1)">SCAN A NEW QR</button>
            </body>
            """
            webView.loadHTMLString(html, baseURL: nil)
        }
    }
}

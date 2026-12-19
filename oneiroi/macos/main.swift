import AppKit
import WebKit
import UniformTypeIdentifiers

private let environment = ProcessInfo.processInfo.environment
private let smoke = CommandLine.arguments.contains("--smoke")
private let hidden = smoke || environment["ORCA_BACKGROUND_LAUNCH"] == "1"
private let trial = Bundle.main.bundleIdentifier == "io.oneiroi.mac.trial"
private let product = trial ? "Oneiroi 试用" : "Oneiroi"
private let defaultPort: UInt16 = trial ? 19828 : 19827
private let port = hidden ? UInt16(environment["ONEIROI_PORT"] ?? "") ?? defaultPort : defaultPort
private let origin = URL(string: "http://127.0.0.1:\(port)/")!
private let home = FileManager.default.homeDirectoryForCurrentUser
// A trial launch must not inherit another instance's project directory or login token.
private let dataPath: URL = {
    if trial && !smoke { return home.appendingPathComponent(".local/share/oneiroi-trial") }
    return environment["ONEIROI_HOME"].map {
        URL(fileURLWithPath: ($0 as NSString).expandingTildeInPath)
    } ?? home.appendingPathComponent(".local/share/oneiroi")
}()
private let tokenOverride: String? = trial ? nil : environment["ONEIROI_TOKEN"]
private let binDirs = ["/Library/Frameworks/Python.framework/Versions/Current/bin",
                       "/opt/homebrew/bin", "/usr/local/bin",
                       home.appendingPathComponent(".local/bin").path]
    + (environment["PATH"] ?? "").split(separator: ":").map(String.init).filter { $0.hasPrefix("/") }
    + ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]

private func launchService() throws -> Process {
    let root = Bundle.main.resourceURL!.appendingPathComponent("oneiroi")
    let choices = environment["ONEIROI_PYTHON"].map { [$0] } ?? binDirs.map { $0 + "/python3" }
    guard let python = choices.first(where: {
        $0.hasPrefix("/") && FileManager.default.isExecutableFile(atPath: $0)
    }) else { throw CocoaError(.fileNoSuchFile) }
    let child = Process()
    child.executableURL = URL(fileURLWithPath: python)
    child.arguments = ["-E", "-s", "-B", "-X", "utf8", root.appendingPathComponent("app.py").path, "--native", "--port", String(port)]
    child.currentDirectoryURL = root
    let keys = ["HOME", "LANG", "LC_ALL", "TMPDIR", "SSL_CERT_FILE", "SSL_CERT_DIR",
                "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
                "CODEX_HOME", "CLAUDE_CONFIG_DIR", "SSH_AUTH_SOCK", "GH_CONFIG_DIR"]
    var env = environment.filter { keys.contains($0.key) }
    env["PATH"] = binDirs.joined(separator: ":")
    env["ONEIROI_HOME"] = dataPath.path
    env["ONEIROI_TOKEN"] = tokenOverride
    child.environment = env
    child.standardInput = FileHandle.nullDevice
    child.standardOutput = FileHandle.nullDevice
    child.standardError = FileHandle.nullDevice
    try child.run()
    return child
}

final class Workbench: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler, URLSessionTaskDelegate {
    private var child: Process?
    private var signalSources = [DispatchSourceSignal]()
    private var window: NSWindow!
    private var webView: WKWebView!
    private var trusted = false
    private var stopping = false
    private var ready = false
    private lazy var session = URLSession(configuration: .ephemeral, delegate: self, delegateQueue: .main)

    func applicationDidFinishLaunching(_ notification: Notification) {
        if smoke && environment["ONEIROI_HOME", default: ""].isEmpty {
            return fail("请将 ONEIROI_HOME 设为临时测试目录。")
        }
        if !hidden, let id = Bundle.main.bundleIdentifier,
           let other = NSRunningApplication.runningApplications(withBundleIdentifier: id).first(where: {
               $0.processIdentifier != getpid() && $0.activationPolicy == .regular
           }), let url = other.bundleURL {
            if Bundle(url: url)?.infoDictionary?["CFBundleVersion"] as? String !=
               Bundle.main.infoDictionary?["CFBundleVersion"] as? String {
                return fail("另一个版本的 Oneiroi 正在运行。请保存工作并按 ⌘Q 退出旧版，再打开此版本。")
            }
            NSWorkspace.shared.openApplication(at: url, configuration: .init())
            NSApp.terminate(nil)
            return
        }
        installMenus()
        let frame = NSRect(x: 0, y: 0, width: 1240, height: 820)
        window = NSWindow(contentRect: frame, styleMask: [.titled, .closable, .miniaturizable, .resizable],
                          backing: .buffered, defer: false)
        window.title = "\(product) · 正在连接本地团队…"
        window.isReleasedWhenClosed = false
        window.contentMinSize = NSSize(width: 680, height: 480)
        window.center()
        let config = WKWebViewConfiguration()
        if hidden { config.websiteDataStore = .nonPersistent() }
        config.userContentController.add(self, name: "chooseRepository")
        webView = WKWebView(frame: frame, configuration: config)
        webView.navigationDelegate = self
        webView.uiDelegate = self
        window.contentView = webView
        if !hidden { showWindow() }
        do { child = try launchService() }
        catch { return fail("请安装 Python 3.10 或更高版本，再重新打开 Oneiroi。") }
        child?.terminationHandler = { [weak self] process in
            guard process.terminationStatus != 0 else { return }
            DispatchQueue.main.async {
                if self?.ready == true { self?.fail("本地服务意外退出，请重新打开 Oneiroi。") }
            }
        }
        for sig in [SIGTERM, SIGINT] {
            signal(sig, SIG_IGN)
            let source = DispatchSource.makeSignalSource(signal: sig, queue: .main)
            source.setEventHandler { NSApp.terminate(nil) }
            source.resume()
            signalSources.append(source)
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 20) {
            if !self.ready { self.fail("启动超时。请检查 Python 3.10+、数据目录和本机 \(port) 端口。") }
        }
        probe()
    }

    private func probe() {
        guard !stopping else { return }
        let request = URLRequest(url: origin.appendingPathComponent("health"),
                                 cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 1)
        session.dataTask(with: request) { data, response, _ in
            DispatchQueue.main.async {
                guard !self.stopping else { return }
                if let data, let response = response as? HTTPURLResponse {
                    guard response.statusCode == 200,
                          (try? JSONDecoder().decode([String:String].self, from: data)) == ["app":"oneiroi"]
                    else { return self.fail("本机 \(port) 端口正被其他服务使用。") }
                    guard response.value(forHTTPHeaderField: "X-Oneiroi-Version") == "0.7.0"
                    else { return self.fail("检测到其他版本的团队服务，请先退出旧版本，再打开 Oneiroi。") }
                    self.webView.load(URLRequest(url: origin, cachePolicy: .reloadIgnoringLocalCacheData))
                } else if let child = self.child, !child.isRunning, child.terminationStatus != 0 {
                    if child.terminationStatus == 75 {
                        return self.fail("团队数据目录正在使用。请回到已打开的 Oneiroi，或在任务完成后退出原服务再试。")
                    }
                    self.fail("无法启动服务。请检查 Python 3.10+、数据目录和本机 \(port) 端口。")
                } else {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) { self.probe() }
                }
            }
        }.resume()
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if action.navigationType == .linkActivated, action.sourceFrame.isMainFrame,
           action.targetFrame == nil, trusted, !hidden, webView.url == origin,
           let url = action.request.url, url.scheme == "https", url.user == nil,
           url.password == nil, url.host != nil {
            NSWorkspace.shared.open(url)
            return decisionHandler(.cancel)
        }
        if action.targetFrame?.isMainFrame == false, action.request.httpMethod == "GET",
           action.request.url == origin.appendingPathComponent("guide") {
            return decisionHandler(.allow)
        }
        guard action.targetFrame?.isMainFrame == true, action.request.url == origin,
              action.request.httpMethod == "GET" else { return decisionHandler(.cancel) }
        trusted = false
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        let file = dataPath.appendingPathComponent("token")
        let expected = tokenOverride.flatMap { $0.isEmpty ? nil : $0 }
            ?? (try? String(contentsOf: file, encoding: .utf8))?.trimmingCharacters(in: .whitespacesAndNewlines)
        webView.evaluateJavaScript("document.querySelector('meta[name=local-access]')?.content") { value, _ in
            guard let expected, !expected.isEmpty, value as? String == expected else {
                return self.fail("本机已有其他数据目录的服务。请先退出该服务，再打开 Oneiroi。")
            }
            guard let url = webView.url, url == origin else { return }
            self.trusted = true
            self.window.title = "\(product) · 团队工作台"
            if smoke { self.checkRendering() } else { self.ready = true }
        }
    }

    private func checkRendering() {
        let script = """
        (() => {
          if (window.oneiroiSmoke) {
            const guide = document.querySelector('iframe.guide')?.contentDocument;
            return guide?.querySelector('h1') ? {...window.oneiroiSmoke, guide: guide.title} : null;
          }
          if (!window.oneiroiPending) {
            if (!document.querySelector('#brief')) return null;
            const repo = "/tmp/Oneiroi 'Demo' 仓库";
            window.oneiroiOpenRepo(repo);
            const prefilled = document.querySelector('.repo-chip span')?.textContent === repo.split('/').pop();
            document.querySelector('[data-a="staff-unrepo"]').click();
            const picker = document.querySelector('#staffMode');
            picker.value = 'manual';
            picker.dispatchEvent(new Event('change', {bubbles: true}));
            const brief = document.querySelector('#brief');
            brief.value = '测试独立团队';
            brief.dispatchEvent(new Event('input', {bubbles: true}));
            window.oneiroiPending = {prefilled};
            document.querySelector('#startStaff').click();
            return null;
          }
          if (!document.querySelector('[data-a="staff-accept"]')) {
            if (intake && isBusy(intake) && !polling) updateIntake({op:'read',id:intake.id},true);
            return null;
          }
          const roles = document.querySelectorAll('.roster-preview > div').length;
          document.querySelector('nav [data-id="org"]').click();
          const employees = document.querySelectorAll('.employee').length;
          window.oneiroiSmoke = {title: document.title, page: document.querySelector('#bar strong')?.textContent,
                                 employees, roles, metrics: document.querySelectorAll('.metrics button').length,
                                 prefilled: window.oneiroiPending.prefilled};
          document.querySelector('[data-a="view"][data-id="guide"]').click();
          return null;
        })()
        """
        webView.evaluateJavaScript(script) { value, error in
            guard error == nil else { return self.fail("工作台渲染或仓库选择接口测试失败。") }
            guard let result = value as? [String:Any] else {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) { self.checkRendering() }
                return
            }
            guard result["prefilled"] as? Bool == true, result["metrics"] as? Int == 4, result["roles"] as? Int == 3,
                  let json = try? JSONSerialization.data(withJSONObject: result, options: [.sortedKeys]) else {
                return self.fail("组织总览或仓库路径检查未通过。")
            }
            self.ready = true
            print(String(decoding: json, as: UTF8.self))
            self.stop()
            exit(0)
        }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        fail("本地工作台加载失败，请重新打开 Oneiroi。")
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        trusted = false
        probe()
    }

    private func stop() {
        stopping = true
        session.invalidateAndCancel()
        if let child, child.isRunning {
            child.terminate()
            child.waitUntilExit()
        }
        child = nil
    }

    func applicationWillTerminate(_ notification: Notification) { stop() }

    private func fail(_ message: String) {
        guard !stopping else { return }
        stop()
        if hidden {
            FileHandle.standardError.write(Data((message + "\n").utf8))
            exit(1)
        }
        let alert = NSAlert()
        alert.messageText = "无法连接 Oneiroi"
        alert.informativeText = message
        alert.runModal()
        NSApp.terminate(nil)
    }

    @objc private func showWindow() {
        guard !hidden, let window else { return }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { showWindow() }
        return true
    }

    func userContentController(_ userContentController: WKUserContentController,
                               didReceive message: WKScriptMessage) {
        guard message.name == "chooseRepository", message.frameInfo.isMainFrame,
              message.webView === webView, message.body as? String == "open",
              message.frameInfo.request.url == origin else { return }
        chooseRepository()
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        guard !hidden, trusted, webView === self.webView, webView.url == origin,
              frame.isMainFrame, frame.request.url == origin else { return completionHandler(nil) }
        let panel = NSOpenPanel()
        panel.title = "选择本机复测回执"
        panel.allowedContentTypes = [.json]
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        panel.beginSheetModal(for: window) { response in
            guard response == .OK, let url = panel.url, self.trusted, webView.url == origin
            else { return completionHandler(nil) }
            completionHandler([url])
        }
    }

    @objc private func chooseRepository() {
        guard trusted, webView.url == origin, !hidden else { return }
        showWindow()
        let panel = NSOpenPanel()
        panel.title = "选择仓库并组队"
        panel.prompt = "选择仓库"
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.beginSheetModal(for: window) { response in
            guard response == .OK, let path = panel.url?.path,
                  self.trusted, self.webView.url == origin else { return }
            self.webView.callAsyncJavaScript("window.oneiroiOpenRepo(path)",
                arguments: ["path": path], in: nil, in: .page, completionHandler: nil)
        }
    }

    private func installMenus() {
        let bar = NSMenu()
        func submenu(_ title: String) -> NSMenu {
            let menu = NSMenu(title: title)
            bar.addItem(withTitle: title, action: nil, keyEquivalent: "").submenu = menu
            return menu
        }
        let app = submenu(product)
        app.addItem(withTitle: "关于 \(product)", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "隐藏 \(product)", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        app.addItem(withTitle: "退出 \(product)", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let file = submenu("文件")
        file.addItem(withTitle: "选择仓库并组队…", action: #selector(chooseRepository), keyEquivalent: "o").target = self
        file.addItem(withTitle: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        let edit = submenu("编辑")
        for (title, action, key) in [("撤销","undo:","z"), ("重做","redo:","Z"),
                                      ("剪切","cut:","x"), ("复制","copy:","c"),
                                      ("粘贴","paste:","v"), ("全选","selectAll:","a")] {
            edit.addItem(withTitle: title, action: Selector(action), keyEquivalent: key)
        }
        let windows = submenu("窗口")
        windows.addItem(withTitle: "显示工作台", action: #selector(showWindow), keyEquivalent: "1").target = self
        windows.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        NSApp.windowsMenu = windows
        NSApp.mainMenu = bar
    }
}

let application = NSApplication.shared
let workbench = Workbench()
application.setActivationPolicy(hidden ? .prohibited : .regular)
application.delegate = workbench
application.run()

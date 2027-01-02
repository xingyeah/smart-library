import Combine
import Foundation
import WebKit

/// Serves `library://app/...` to the web view. Each request is forwarded to the server; the page shell,
/// translations and the books read online are stored on the way through, progress is queued while offline, and
/// when the server cannot be reached `OfflineResponder` answers instead.
///
/// A failed request is not proof the server is gone: the client first probes every address and retries once on
/// the one that answers. Only when no address answers does the app go offline, and then it probes again, less often
/// the longer it stays offline (`recoveryDelay`), until one does. A network change probes at once regardless.
@MainActor
final class LibrarySchemeHandler: NSObject, WKURLSchemeHandler, ObservableObject {
    static let scheme = "library"
    static let startURL = URL(string: "library://app/")!

    /// True for the pages this web view may show: the app's own `library://` pages and blank frames. The web view
    /// carries the native bridge (delete offline books, start downloads), so no other site may load in it.
    static func isLibraryPage(_ url: URL) -> Bool {
        guard let scheme = url.scheme?.lowercased() else { return false }
        return scheme == Self.scheme || scheme == "about"
    }
    /// Seconds to wait before probe number `failures + 1` while offline: 10, 30, 60, then every 300.
    private static let recoverySeconds: [UInt64] = [10, 30, 60, 300]

    static func recoveryDelay(afterFailures failures: Int) -> UInt64 {
        recoverySeconds[min(max(failures, 0), recoverySeconds.count - 1)] * 1_000_000_000
    }

    @Published private(set) var isOffline = false
    /// False until the first probe has picked an address or found none; the launch screen shows this.
    @Published private(set) var hasCheckedServer = false
    /// True while `/` had to be answered with the built-in offline fallback HTML because no shell was cached yet.
    @Published private(set) var isShowingFallback = false
    private let client: ServerClient
    private let store: OfflineStore
    private var activeTasks = [ObjectIdentifier: Task<Void, Never>]()
    private var hasFlushedProgress = false
    private var isFlushing = false
    private var recoveryTask: Task<Void, Never>?
    /// The first request waits for this, so a LAN address that cannot be reached from cellular is never tried first.
    private var startupCheck: Task<Void, Never>?

    init(client: ServerClient, store: OfflineStore) {
        self.client = client
        self.store = store
        super.init()
        startupCheck = Task {
            await checkServer()
            hasCheckedServer = true
        }
    }

    /// Re-picks the address (for example after Wi-Fi ↔ cellular) and updates the online state.
    func checkServer() async {
        if await client.probe() { markOnline() } else { markOffline() }
    }

    private enum FetchOutcome {
        case response(ProxyResponse)
        case offlineFallback
        case cancelled
    }

    func webView(_ webView: WKWebView, start task: WKURLSchemeTask) {
        let key = ObjectIdentifier(task)
        let request = Self.proxyRequest(from: task.request)
        activeTasks[key] = Task { [weak self] in
            guard let self else { return }
            let response = await self.respondIfActive(to: request)
            guard !Task.isCancelled, let response else {
                self.activeTasks.removeValue(forKey: key)
                return
            }
            self.finish(task, with: response)
        }
    }

    func webView(_ webView: WKWebView, stop task: WKURLSchemeTask) {
        activeTasks.removeValue(forKey: ObjectIdentifier(task))?.cancel()
    }

    func respond(to request: ProxyRequest) async -> ProxyResponse {
        if let response = await respondCore(to: request) { return response }
        return await offlineResponse(to: request)
    }

    /// The offline answer is read from disk, which must not block the main thread the page's requests arrive on.
    private func offlineResponse(to request: ProxyRequest) async -> ProxyResponse {
        let store = store
        let response = await Task.detached(priority: .userInitiated) {
            OfflineResponder.respond(to: request, store: store)
        }.value
        let isShell = request.path == "/" || request.path == "/index.html"
        if isShell && response.status >= 400 {
            isShowingFallback = true
            return Self.offlineShellResponse()
        }
        if isShell { isShowingFallback = false }
        return response
    }

    private static func offlineShellResponse() -> ProxyResponse {
        let html = """
        <!doctype html>
        <html lang="zh-CN">
        <head>
        <meta charset="utf-8">
        <meta name="viewport" content="width=device-width,initial-scale=1">
        <style>
          html,body{margin:0;padding:0;width:100%;height:100%;background:#121212;color:#f5f5f5;
            font-family:-apple-system,BlinkMacSystemFont,sans-serif;}
          .wrap{box-sizing:border-box;min-height:100%;display:flex;flex-direction:column;
            align-items:center;justify-content:center;padding:32px;text-align:center;}
          h1{margin:0 0 12px;font-size:22px;font-weight:700;}
          p{margin:0 0 28px;font-size:15px;line-height:1.6;color:#b8b8b8;max-width:340px;}
          .actions{display:flex;gap:14px;flex-wrap:wrap;justify-content:center;}
          button{min-width:128px;min-height:48px;padding:12px 20px;font-size:16px;font-weight:600;
            border:1.5px solid #f5f5f5;border-radius:10px;}
          .primary{background:#f5f5f5;color:#121212;}
          .secondary{background:transparent;color:#f5f5f5;}
        </style>
        </head>
        <body>
        <div class="wrap">
          <h1>连不上书库服务器</h1>
          <p>本机还没有缓存书库页面。请检查网络或 Tailscale，也可以在「App 设置」里修改服务器地址。</p>
          <div class="actions">
            <button class="primary" onclick="send('reconnect')">重新连接</button>
            <button class="secondary" onclick="send('settings')">App 设置</button>
          </div>
        </div>
        <script>
          function send(action){
            if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.library) {
              window.webkit.messageHandlers.library.postMessage({action: action});
            } else if (action === 'reconnect') {
              location.reload();
            }
          }
          send('ready');
        </script>
        </body>
        </html>
        """
        return ProxyResponse(status: 200, headers: ["Content-Type": "text/html; charset=utf-8"], body: Data(html.utf8))
    }

    private func respondIfActive(to request: ProxyRequest) async -> ProxyResponse? {
        guard !Task.isCancelled else { return nil }
        return await respondCore(to: request)
    }

    private func respondCore(to request: ProxyRequest) async -> ProxyResponse? {
        if request.method == "POST", let bookID = request.bookID, request.path.hasSuffix("/progress") {
            return await saveProgress(request, bookID: bookID)
        }
        await startupCheck?.value
        guard !Task.isCancelled else { return nil }
        if isOffline { return await offlineResponse(to: request) }
        switch await sendWithRetry(request) {
        case .cancelled:
            return nil
        case .offlineFallback:
            return await offlineResponse(to: request)
        case let .response(response):
            if request.path == "/" || request.path == "/index.html" { isShowingFallback = false }
            remember(response, for: request)
            return response
        }
    }

    private func sendWithRetry(_ request: ProxyRequest) async -> FetchOutcome {
        guard !Task.isCancelled else { return .cancelled }
        do {
            let response = try await client.send(request)
            markOnline()
            return .response(response)
        } catch is CancellationError {
            return .cancelled
        } catch let error as URLError where error.code == .cancelled {
            return .cancelled
        } catch {
            NSLog("Request failed, probing addresses: path=%@ error=%@", request.path, error.localizedDescription)
        }
        guard !Task.isCancelled else { return .cancelled }
        guard await client.probe() else {
            guard !Task.isCancelled else { return .cancelled }
            markOffline()
            return .offlineFallback
        }
        guard !Task.isCancelled else { return .cancelled }
        do {
            let response = try await client.send(request)
            markOnline()
            return .response(response)
        } catch is CancellationError {
            return .cancelled
        } catch let error as URLError where error.code == .cancelled {
            return .cancelled
        } catch {
            // The server answered the probe, so one slow request does not make the app offline
            NSLog("Request failed after retry: path=%@ error=%@", request.path, error.localizedDescription)
            return .offlineFallback
        }
    }

    // MARK: progress

    private func saveProgress(_ request: ProxyRequest, bookID: Int) async -> ProxyResponse {
        let body = Self.stampOpenedAt(request.body ?? Data())
        store.saveLastProgress(body, bookID: bookID)
        let stamped = ProxyRequest(method: "POST", pathAndQuery: request.pathAndQuery, body: body, headers: request.headers)
        await startupCheck?.value
        if !isOffline, case let .response(response) = await sendWithRetry(stamped) {
            // A 401/403 (token replaced) or 5xx did not take the progress: keep it for the next replay
            if !Self.isProgressSettled(status: response.status) { store.queueProgress(body, bookID: bookID) }
            return response
        }
        store.queueProgress(body, bookID: bookID)
        return .json(["ok": true, "queued": true])
    }

    /// True when the server took the progress (2xx) or will never take it (400 bad body, 404 book gone). Any other
    /// answer, such as 403 after the token was replaced, only means "not now", so the queued progress must stay.
    static func isProgressSettled(status: Int) -> Bool {
        (200..<300).contains(status) || status == 400 || status == 404
    }

    /// The server keeps the newest progress by `opened_at`, so a queued save replayed later must carry the time
    /// it was made.
    static func stampOpenedAt(_ body: Data) -> Data {
        guard var json = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any] else { return body }
        if json["opened_at"] == nil { json["opened_at"] = Int(Date().timeIntervalSince1970 * 1000) }
        return (try? JSONSerialization.data(withJSONObject: json)) ?? body
    }

    private func flushPendingProgress() async {
        guard !isFlushing else { return }
        isFlushing = true
        defer { isFlushing = false }
        for item in store.pendingProgress() {
            let request = ProxyRequest(method: "POST", pathAndQuery: "/api/books/\(item.bookID)/progress",
                                       body: item.body, headers: ["Content-Type": "application/json"])
            do {
                let response = try await client.send(request)
                if Self.isProgressSettled(status: response.status) {
                    store.clearPendingProgress(item.bookID, ifMatching: item.body)
                } else {
                    hasFlushedProgress = false  // still queued: the next answer from the server replays it again
                }
            } catch {
                NSLog("Progress replay failed: bookId=%d error=%@", item.bookID, error.localizedDescription)
                hasFlushedProgress = false
                return
            }
        }
    }

    // MARK: online state

    private func markOnline() {
        let wasOffline = isOffline
        if wasOffline { isOffline = false }
        recoveryTask?.cancel()
        recoveryTask = nil
        if wasOffline || !hasFlushedProgress {
            hasFlushedProgress = true
            Task { await flushPendingProgress() }
        }
    }

    private func markOffline() {
        guard !isOffline else { return }
        NSLog("No server address answered, using offline store")
        isOffline = true
        recoveryTask = Task { [weak self] in
            var failures = 0
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: Self.recoveryDelay(afterFailures: failures))
                guard !Task.isCancelled, let self else { return }
                if await self.client.probe() {
                    self.markOnline()
                    return
                }
                failures += 1
            }
        }
    }

    // MARK: helpers

    /// Whole book files are too big to keep as a side effect of reading; progress is stored separately.
    private static let uncachedBookSuffixes = ["/stream", "/download", "/progress"]

    private func remember(_ response: ProxyResponse, for request: ProxyRequest) {
        guard response.status == 200 else { return }
        if request.method == "GET", let bookID = request.bookID, !store.isDownloaded(bookID),
           !Self.uncachedBookSuffixes.contains(where: request.path.hasSuffix) {
            store.putReadThroughAsync(response, for: request, bookID: bookID)
            return
        }
        let isShell = request.path == "/" || request.path == "/index.html"
            || request.path.hasPrefix("/vendor/") || request.path.hasPrefix("/assets/")
        let isTranslation = request.method == "POST" && request.path.hasPrefix("/api/translate")
        // shortcut: translations are kept forever with no size cap; add eviction if the folder grows large
        guard isShell || isTranslation else { return }
        store.putAsync(response, key: OfflineStore.key(for: OfflineResponder.shellRequest(request)), bookID: nil)
    }

    private func finish(_ task: WKURLSchemeTask, with response: ProxyResponse) {
        guard activeTasks.removeValue(forKey: ObjectIdentifier(task)) != nil, let url = task.request.url else { return }
        var headers = response.headers
        if response.status != 204 && response.status != 304 {
            headers["Content-Length"] = String(response.body.count)
        }
        let path = url.path
        let isShellPageOrAppBundle = path.isEmpty || path == "/" || path == "/index.html" || path.hasPrefix("/assets/")
        if isShellPageOrAppBundle || headers["Cache-Control"] == nil {
            // Keep app shell/assets fresh on update while honoring backend cache headers on covers, vendor libs, and rendered pages
            headers["Cache-Control"] = "no-cache"
        }
        guard let http = HTTPURLResponse(url: url, statusCode: response.status, httpVersion: "HTTP/1.1",
                                         headerFields: headers) else {
            task.didFailWithError(URLError(.badServerResponse))
            return
        }
        task.didReceive(http)
        if !response.body.isEmpty { task.didReceive(response.body) }
        task.didFinish()
    }

    private static func proxyRequest(from request: URLRequest) -> ProxyRequest {
        let comps = request.url.flatMap { URLComponents(url: $0, resolvingAgainstBaseURL: false) }
        let path = comps?.percentEncodedPath.isEmpty == false ? comps!.percentEncodedPath : "/"
        let pathAndQuery = comps?.percentEncodedQuery.map { "\(path)?\($0)" } ?? path
        return ProxyRequest(method: request.httpMethod ?? "GET", pathAndQuery: pathAndQuery,
                            body: request.httpBody ?? readStream(request.httpBodyStream),
                            headers: request.allHTTPHeaderFields ?? [:])
    }

    private static func readStream(_ stream: InputStream?) -> Data? {
        guard let stream else { return nil }
        stream.open()
        defer { stream.close() }
        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 16_384)
        while stream.hasBytesAvailable {
            let count = stream.read(&buffer, maxLength: buffer.count)
            if count <= 0 { break }
            data.append(buffer, count: count)
        }
        return data
    }
}

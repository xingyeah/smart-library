import Combine
import Foundation

/// A request as the web page made it, before it is sent to the server or answered from the offline store.
/// The query is kept exactly as the page encoded it, since re-encoding query items would leave `&` and `+`
/// inside values unescaped.
struct ProxyRequest {
    let method: String
    let path: String
    let rawQuery: String?
    let body: Data?
    let headers: [String: String]

    init(method: String, pathAndQuery: String, body: Data? = nil, headers: [String: String] = [:]) {
        let comps = URLComponents(string: pathAndQuery)
        self.method = method
        self.path = comps?.percentEncodedPath ?? pathAndQuery
        self.rawQuery = comps?.percentEncodedQuery
        self.body = body
        self.headers = headers
    }

    var pathAndQuery: String { rawQuery.map { "\(path)?\($0)" } ?? path }

    var queryItems: [URLQueryItem] {
        var comps = URLComponents()
        comps.percentEncodedQuery = rawQuery
        return comps.queryItems ?? []
    }

    func query(_ name: String) -> String? { queryItems.first { $0.name == name }?.value }

    /// `/api/books/<id>...` → id; nil for any other path.
    var bookID: Int? {
        let parts = path.split(separator: "/")
        guard parts.count >= 3, parts[0] == "api", parts[1] == "books" else { return nil }
        return Int(parts[2])
    }
}

struct ProxyResponse {
    let status: Int
    let headers: [String: String]
    let body: Data

    var contentType: String { headers["Content-Type"] ?? "application/octet-stream" }

    static func json(_ object: Any, status: Int = 200) -> ProxyResponse {
        let body = (try? JSONSerialization.data(withJSONObject: object)) ?? Data("{}".utf8)
        return ProxyResponse(status: status, headers: ["Content-Type": "application/json; charset=utf-8"], body: body)
    }

    static let offlineUnavailable = json(["ok": false, "error": "离线不可用：此内容未下载"], status: 503)
}

/// What came back when an address was asked whether it is the library.
enum PingAnswer {
    case library
    /// Something accepts connections there, but no library answers in time.
    case silent
    case unreachable
}

/// Talks to the library server. The LAN token goes in the `lib_token` cookie the gate expects, so the web
/// page never sees it. Requests go to `activeBaseURL`; `probe()` picks it from the configured addresses.
@MainActor
final class ServerClient: ObservableObject {
    /// Long enough for a slow PDF page render over Tailscale on cellular; a probe decides reachability instead.
    private static let requestTimeout: TimeInterval = 30
    private nonisolated static let probeTimeout: TimeInterval = 4
    /// Each later address starts this much after the one before, so a LAN address that answers wins over Tailscale.
    private nonisolated static let probeStagger: UInt64 = 300_000_000
    /// Answers without a token, so the token is never sent to an address that is not (yet) known to be this server.
    private nonisolated static let pingPath = "/api/ping"
    private nonisolated static let pingAppName = "smart-library"
    private static let connectionPath = "/api/connection"
    private static let verifyPath = "/api/stats"
    private nonisolated static let passedHeaders = ["Range", "Content-Type", "Accept", "If-None-Match"]
    private nonisolated static let returnedHeaders = ["Content-Type", "Content-Range", "Accept-Ranges", "Content-Disposition", "ETag", "Cache-Control"]

    private(set) var config: ServerConfig
    @Published private(set) var activeBaseURL: URL
    /// Called when the address list changes (sync or delete), so it can be saved.
    var onAddressesChange: ((ServerConfig) -> Void)?
    private let session: URLSession
    private var runningProbe: Task<Bool, Never>?
    /// The last probe or manual switch; the next one waits for it, so that they do not overwrite each other's choice.
    private var lastChoice: Task<Void, Never>?
    /// Chosen by the user; wins over the usual order until the network changes or it stops answering.
    private var pickedAddress: URL?
    private var networkGeneration = 0

    /// `protocolClasses` lets the self-test stand in for the network.
    init(config: ServerConfig, protocolClasses: [AnyClass] = []) {
        self.config = config
        activeBaseURL = config.addresses.first ?? config.baseURL
        let conf = URLSessionConfiguration.ephemeral
        conf.timeoutIntervalForRequest = Self.requestTimeout
        conf.httpShouldSetCookies = false
        conf.httpCookieStorage = nil
        conf.urlCache = nil
        conf.protocolClasses = protocolClasses + (conf.protocolClasses ?? [])
        session = URLSession(configuration: conf)
    }

    /// Throws `URLError` when the server cannot be reached; HTTP error statuses are returned, not thrown.
    func send(_ request: ProxyRequest) async throws -> ProxyResponse {
        try await Self.send(request, to: activeBaseURL, token: config.token, session: session, timeout: nil)
    }

    func get(_ pathAndQuery: String) async throws -> ProxyResponse {
        try await send(ProxyRequest(method: "GET", pathAndQuery: pathAndQuery))
    }

    /// Downloads a whole file without keeping it in memory. `onProgress` gets values from 0 to 1.
    /// Throws `URLError` when the server cannot be reached; the HTTP status is returned with the temporary file,
    /// which the caller has to move or delete.
    func download(_ path: String, onProgress: @escaping @Sendable (Double) -> Void) async throws -> (file: URL, status: Int) {
        guard let url = URL(string: path, relativeTo: activeBaseURL) else { throw URLError(.badURL) }
        var request = URLRequest(url: url)
        if !config.token.isEmpty { request.setValue("lib_token=\(config.token)", forHTTPHeaderField: "Cookie") }
        let (file, response) = try await session.download(for: request, delegate: DownloadProgress(onProgress))
        guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
        return (file, http.statusCode)
    }

    /// Tries every address (staggered, first answer wins) and switches to the one that answered. Returns false when
    /// none did. Calls made while a probe runs wait for that probe.
    func probe() async -> Bool {
        if let runningProbe { return await runningProbe.value }
        let task = Task { await inTurn { await self.runProbe() } }
        runningProbe = task
        let isReachable = await task.value
        runningProbe = nil
        return isReachable
    }

    /// Addresses that did not answer on the former network may do so now; a probe that is under way starts over.
    func onNetworkChange() {
        pickedAddress = nil
        networkGeneration += 1
    }

    /// Switches to `address` if the library answers there, and stays there until the network changes.
    func switchTo(_ address: URL) async -> PingAnswer {
        await inTurn {
            let generation = self.networkGeneration
            let answer = await Self.ping(address, session: self.session)
            guard answer == .library else { return answer }
            if generation == self.networkGeneration { self.pickedAddress = address }
            self.activeBaseURL = address
            return answer
        }
    }

    private func inTurn<Result: Sendable>(_ choose: @escaping @MainActor () async -> Result) async -> Result {
        let previous = lastChoice
        let choice = Task {
            await previous?.value
            return await choose()
        }
        lastChoice = Task { _ = await choice.value }
        return await choice.value
    }

    private func runProbe() async -> Bool {
        var answering: URL?
        var generation: Int
        repeat {
            generation = networkGeneration
            answering = await findPickedAddress()
            if answering == nil { answering = await findAnsweringAddress() }
        } while generation != networkGeneration
        guard let answering else { return false }
        activeBaseURL = answering
        return true
    }

    private func findPickedAddress() async -> URL? {
        guard let picked = pickedAddress else { return nil }
        if await Self.ping(picked, session: session) == .library { return picked }
        pickedAddress = nil
        return nil
    }

    private func findAnsweringAddress() async -> URL? {
        let session = session
        return await withTaskGroup(of: URL?.self) { group -> URL? in
            for (index, base) in config.addresses.enumerated() {
                group.addTask {
                    if index > 0 { try? await Task.sleep(nanoseconds: UInt64(index) * Self.probeStagger) }
                    guard !Task.isCancelled else { return nil }
                    return await Self.ping(base, session: session) == .library ? base : nil
                }
            }
            for await base in group {
                if let base {
                    group.cancelAll()
                    return base
                }
            }
            return nil
        }
    }

    private nonisolated static func ping(_ base: URL, session: URLSession) async -> PingAnswer {
        guard let url = URL(string: pingPath, relativeTo: base) else { return .unreachable }
        let observer = ConnectionObserver()
        do {
            let request = URLRequest(url: url, timeoutInterval: probeTimeout)
            let (body, response) = try await session.data(for: request, delegate: observer)
            // Anything else answering on this address (a router page, another device) is not the library
            return (response as? HTTPURLResponse)?.statusCode == 200 && isLibraryPing(body) ? .library : .silent
        } catch {
            return observer.hasConnected ? .silent : .unreachable
        }
    }

    private nonisolated static func isLibraryPing(_ body: Data) -> Bool {
        let json = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any]
        return json?["app"] as? String == pingAppName
    }

    /// The addresses the server reports at `/api/connection`; nil when it cannot be reached or does not report any
    /// (an older server answers 404).
    func fetchReportedAddresses() async -> [URL]? {
        guard let response = try? await get(Self.connectionPath), response.status == 200,
              let json = (try? JSONSerialization.jsonObject(with: response.body)) as? [String: Any],
              let reported = json["addresses"] as? [String] else { return nil }
        return reported.compactMap(URL.init(string:))
    }

    /// Adds the addresses not known yet and returns how many were added.
    func addAddresses(_ urls: [URL]) -> Int {
        let updated = config.adding(urls)
        let added = updated.addresses.count - config.addresses.count
        if added > 0 { apply(updated) }
        return added
    }

    enum AddAddressOutcome: Equatable {
        case added, alreadyKnown, tokenRejected, unreachable
        case unexpectedStatus(Int)
    }

    /// Adds `url` once the server there accepts the saved token, so a typo or another device's address never
    /// enters the list. The probe picks it up afterwards like any other address.
    func addVerifiedAddress(_ url: URL) async -> AddAddressOutcome {
        guard !config.addresses.contains(url) else { return .alreadyKnown }
        let request = ProxyRequest(method: "GET", pathAndQuery: Self.verifyPath)
        guard let response = try? await Self.send(request, to: url, token: config.token, session: session,
                                                  timeout: Self.probeTimeout) else { return .unreachable }
        switch response.status {
        case 200:
            _ = addAddresses([url])
            return .added
        case 403: return .tokenRejected
        default: return .unexpectedStatus(response.status)
        }
    }

    func removeAddress(_ url: URL) {
        apply(config.removing(url))
        if pickedAddress == url { pickedAddress = nil }
        if !config.addresses.contains(activeBaseURL) { activeBaseURL = config.addresses[0] }
    }

    private func apply(_ updated: ServerConfig) {
        guard updated != config else { return }
        config = updated
        onAddressesChange?(updated)
    }

    private nonisolated static func send(_ request: ProxyRequest, to base: URL, token: String, session: URLSession,
                                         timeout: TimeInterval?) async throws -> ProxyResponse {
        guard let url = URL(string: request.pathAndQuery, relativeTo: base) else {
            throw URLError(.badURL)
        }
        var urlRequest = URLRequest(url: url)
        urlRequest.httpMethod = request.method
        urlRequest.httpBody = request.body
        if let timeout { urlRequest.timeoutInterval = timeout }
        for name in passedHeaders {
            if let value = request.headers[name] { urlRequest.setValue(value, forHTTPHeaderField: name) }
        }
        if !token.isEmpty { urlRequest.setValue("lib_token=\(token)", forHTTPHeaderField: "Cookie") }
        let (data, response) = try await session.data(for: urlRequest)
        guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
        var headers: [String: String] = [:]
        for name in returnedHeaders {
            if let value = http.value(forHTTPHeaderField: name) { headers[name] = value }
        }
        return ProxyResponse(status: http.statusCode, headers: headers, body: data)
    }
}

/// Whether a request got as far as a connection, which its error alone does not tell when it timed out.
private final class ConnectionObserver: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    private let lock = NSLock()
    private var isConnected = false

    var hasConnected: Bool { lock.withLock { isConnected } }

    func urlSession(_ session: URLSession, task: URLSessionTask, didFinishCollecting metrics: URLSessionTaskMetrics) {
        lock.withLock { isConnected = metrics.transactionMetrics.contains { $0.connectEndDate != nil } }
    }
}

/// Reports the progress of one download task; the async `URLSession` methods do not call the download delegate.
private final class DownloadProgress: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    private let onProgress: @Sendable (Double) -> Void
    private var observation: NSKeyValueObservation?

    init(_ onProgress: @escaping @Sendable (Double) -> Void) { self.onProgress = onProgress }

    func urlSession(_ session: URLSession, didCreateTask task: URLSessionTask) {
        observation = task.progress.observe(\.fractionCompleted) { [onProgress] progress, _ in
            onProgress(progress.fractionCompleted)
        }
    }
}

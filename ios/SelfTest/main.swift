// Self-check of the app's proxy and offline logic, run on macOS against the local server:
//   ios/SelfTest/run.sh [epubBookId] [pdfBookId]
// It downloads two books into a temporary store, then answers requests with the server unreachable.
import Foundation
import Network

/// Answers `/api/ping` on the hosts in `libraries` after `delay`; every other host is unreachable.
final class StubNetwork: URLProtocol {
    nonisolated(unsafe) static var libraries: Set<String> = []
    nonisolated(unsafe) static var delay: TimeInterval = 0

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        // Decided at the start, as a request belongs to the network it was sent on
        let isLibrary = Self.libraries.contains(request.url?.host ?? "")
        Thread.sleep(forTimeInterval: Self.delay)
        guard isLibrary else {
            client?.urlProtocol(self, didFailWithError: URLError(.cannotConnectToHost))
            return
        }
        let response = HTTPURLResponse(url: request.url!, statusCode: 200, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(#"{"app":"smart-library"}"#.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

/// A server that answers `/api/ping` and takes progress POSTs with whatever status the test sets.
final class StubServer: URLProtocol {
    nonisolated(unsafe) static var progressStatus = 403
    nonisolated(unsafe) static var progressPosts = 0

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        let path = request.url?.path ?? ""
        var status = 200
        var body = Data()
        if path == "/api/ping" {
            body = Data(#"{"app":"smart-library"}"#.utf8)
        } else if path.hasSuffix("/progress") {
            status = Self.progressStatus
            Self.progressPosts += 1
        }
        let response = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil,
                                       headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: body)
        client?.urlProtocolDidFinishLoading(self)
    }
    override func stopLoading() {}
}

@main
@MainActor
enum SelfTest {
    static var failures = 0

    static func check(_ condition: Bool, _ label: String) {
        print(condition ? "PASS" : "FAIL", label)
        if !condition { failures += 1 }
    }

    static func main() async {
        let args = CommandLine.arguments
        let epubID = args.count > 1 ? Int(args[1]) ?? 7332 : 7332
        let pdfID = args.count > 2 ? Int(args[2]) ?? 4935 : 4935
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("library-selftest-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: root) }
        let store = OfflineStore(root: root)

        checkPureLogic()
        checkKoreaderBooks()
        await checkAddressChoice()
        await checkDownloads(store: store, bookIDs: [epubID, pdfID])
        await checkOffline(store: store, epubID: epubID, pdfID: pdfID)
        await checkProgressReplay(store: store)
        await checkProgressKeptWhenRejected()
        await checkAddressFailover()
        await checkReadThrough(pdfID: pdfID)
        print(failures == 0 ? "ALL PASSED" : "\(failures) FAILED")
        exit(failures == 0 ? 0 : 1)
    }

    static func checkKoreaderBooks() {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("library-selftest-koreader-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: folder) }
        let store = KoreaderBookStore(folder: folder)
        func makeDownload(_ content: String) -> URL {
            let file = FileManager.default.temporaryDirectory.appendingPathComponent("library-selftest-\(UUID().uuidString)")
            try? Data(content.utf8).write(to: file)
            return file
        }
        let errorPage = makeDownload("<html>")
        check((try? store.add(errorPage, bookID: 7, format: .epub)) == nil && store.existingFile(7) == nil,
              "a file that is no book is not handed to KOReader")
        try? FileManager.default.removeItem(at: errorPage)
        let added = try? store.add(makeDownload("junk%PDF-1.7"), bookID: 7, format: .pdf)
        check(added?.lastPathComponent == "7.pdf" && store.existingFile(7) == added, "book is stored under its number")

        let info = KoreaderBookInfo(detail: ["title": "A \"b\"\n1", "authors": [["name": "X"], ["name": " "], ["name": "Y"]]])
        check(info?.lua.contains(#"["title"] = "A \"b\"\0101","#) == true, "title is quoted for Lua")
        check(info?.lua.contains(#"["authors"] = "X\010Y","#) == true, "one author per line")
        check(KoreaderBookInfo(detail: ["title": " "]) == nil, "no title, no info")
        let settings = folder.appendingPathComponent("7.sdr/custom_metadata.lua")
        if let info { try? store.saveInfo(info, bookID: 7) }
        if let other = KoreaderBookInfo(detail: ["title": "Other"]) { try? store.saveInfo(other, bookID: 7) }
        check((try? String(contentsOf: settings, encoding: .utf8)) == info?.lua, "a title that is there is kept")
    }

    /// Which address is used when the user picks one, when that fails, and when the network changes.
    static func checkAddressChoice() async {
        let home = URL(string: "http://home.invalid")!, away = URL(string: "http://away.invalid")!
        let client = ServerClient(config: ServerConfig(baseURL: home, token: "", addresses: [home, away]),
                                  protocolClasses: [StubNetwork.self])
        StubNetwork.libraries = ["home.invalid", "away.invalid"]
        _ = await client.probe()
        check(client.activeBaseURL == home, "the first address wins when both answer")
        let picked = await client.switchTo(away)
        check(picked == .library && client.activeBaseURL == away, "a picked address is used")
        _ = await client.probe()
        check(client.activeBaseURL == away, "a probe keeps the picked address")
        client.onNetworkChange()
        _ = await client.probe()
        check(client.activeBaseURL == home, "the usual order applies again on another network")

        StubNetwork.libraries = ["home.invalid"]
        let failed = await client.switchTo(away)
        check(failed == .unreachable && client.activeBaseURL == home, "a picked address that fails changes nothing")
        StubNetwork.libraries = ["home.invalid", "away.invalid"]
        _ = await client.switchTo(away)
        StubNetwork.libraries = ["home.invalid"]
        let isReachable = await client.probe()
        check(isReachable && client.activeBaseURL == home, "a picked address that stops answering is given up")

        StubNetwork.delay = 0.5
        StubNetwork.libraries = []
        async let changing = client.probe()
        try? await Task.sleep(nanoseconds: 200_000_000)
        StubNetwork.libraries = ["away.invalid"]
        client.onNetworkChange()
        let isFound = await changing
        check(isFound && client.activeBaseURL == away, "a probe under way starts over on another network")
        StubNetwork.libraries = ["home.invalid", "away.invalid"]
        async let probing = client.probe()
        async let switching = client.switchTo(away)
        _ = await (probing, switching)
        check(client.activeBaseURL == away, "a probe under way does not undo a picked address")
        StubNetwork.delay = 0
        await checkSilentAddress()
    }

    /// A computer that accepts connections while its library hangs is told apart from one that is not there.
    static func checkSilentAddress() async {
        guard let listener = try? NWListener(using: .tcp, on: .any) else { return check(false, "test listener starts") }
        listener.newConnectionHandler = { $0.start(queue: .main) }
        listener.start(queue: .main)
        defer { listener.cancel() }
        for _ in 0..<20 where (listener.port?.rawValue ?? 0) == 0 { try? await Task.sleep(nanoseconds: 50_000_000) }
        let hanging = URL(string: "http://127.0.0.1:\(listener.port?.rawValue ?? 0)")!
        let client = ServerClient(config: ServerConfig(baseURL: hanging, token: ""))
        check(await client.switchTo(hanging) == .silent, "an address that connects without answering is silent")
        check(await client.switchTo(URL(string: "http://127.0.0.1:1")!) == .unreachable, "a refused connection is unreachable")
        check(await client.switchTo(URL(string: "http://192.0.2.1:8765")!) == .unreachable, "an address nobody has is unreachable")
    }

    static func checkPureLogic() {
        let config = try? ServerConfig.parse(" http://192.168.1.5:8765/?token=abc ")
        check(config?.baseURL.absoluteString == "http://192.168.1.5:8765" && config?.token == "abc", "parse token URL")
        check((try? ServerConfig.parse("not a url")) == nil, "reject bad URL")
        let bare = try? ServerConfig.parse("http://10.0.0.2:8765")
        check(bare?.withFallbackToken("saved").token == "saved", "saved token fills an address without one")
        check(config?.withFallbackToken("saved").token == "abc", "token in the address beats the saved one")
        check(bare?.withFallbackToken("").token == "", "no saved token leaves it empty")
        check(ServerConfig.address(fromTyped: "192.168.1.8")?.absoluteString == "http://192.168.1.8:8765", "typed IP gets scheme and default port")
        check(ServerConfig.address(fromTyped: " 192.168.1.8:9000 ")?.absoluteString == "http://192.168.1.8:9000", "typed port is kept")
        check(ServerConfig.address(fromTyped: "http://100.78.44.4:8765/")?.absoluteString == "http://100.78.44.4:8765", "typed URL loses its slash")
        check(["100.64.0.1", "100.127.9.9"].allSatisfy { ServerConfig.isTailnetAddress(URL(string: "http://\($0):8765")!) }
              && ["100.128.0.1", "192.168.1.8", "100.64.0", "mac.tail"].allSatisfy { !ServerConfig.isTailnetAddress(URL(string: "http://\($0):8765")!) },
              "Tailscale addresses are 100.64.0.0/10")
        check(ServerConfig.address(fromTyped: "") == nil && ServerConfig.address(fromTyped: "192.168.1.8/x?token=a") == nil, "typed address rejects empty, path and token")
        let scratchRoot = FileManager.default.temporaryDirectory.appendingPathComponent("library-selftest-partial-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: scratchRoot) }
        let scratch = OfflineStore(root: scratchRoot)
        let position = Data(#"{"chapter_idx":4}"#.utf8)
        scratch.saveLastProgress(position, bookID: 9)  // read online, then a download that never finished
        scratch.saveDetail(Data("{}".utf8), bookID: 9)
        scratch.saveLastProgress(position, bookID: 10)  // a finished download
        scratch.saveDetail(Data("{}".utf8), bookID: 10)
        scratch.markComplete(10)
        scratch.discardIncompleteBooks()
        check(scratch.lastProgress(9)?["chapter_idx"] as? Int == 4 && scratch.details().count == 1, "a failed download keeps the reading position, a finished one stays")
        scratch.saveDetail(Data("{}".utf8), bookID: 9)
        scratch.discardPartialBook(9)
        check(scratch.lastProgress(9) != nil && scratch.downloadedBookIDs() == [10], "discarding a partial book keeps progress.json")
        let withV = ProxyRequest(method: "GET", pathAndQuery: "/api/books/1/pdf_page/3?v=abc")
        let without = ProxyRequest(method: "GET", pathAndQuery: "/api/books/1/pdf_page/3")
        check(OfflineStore.key(for: withV) == OfflineStore.key(for: without), "cache key ignores v")
        let asset = ProxyRequest(method: "GET", pathAndQuery: "/api/books/1/epub_asset?path=a%26b.jpg")
        check(asset.query("path") == "a&b.jpg" && asset.pathAndQuery.hasSuffix("a%26b.jpg"), "query kept as encoded")
        let html = #"<img src="/api/books/9/epub_asset?path=OEBPS%2Fi.jpg&amp;x=1"/>"#
        check(BookDownloader.assetPaths(in: html) == ["/api/books/9/epub_asset?path=OEBPS%2Fi.jpg&x=1"], "asset URL extraction")
        let stamped = LibrarySchemeHandler.stampOpenedAt(Data(#"{"chapter_idx":2}"#.utf8))
        let json = (try? JSONSerialization.jsonObject(with: stamped)) as? [String: Any]
        check(json?["opened_at"] != nil && json?["chapter_idx"] as? Int == 2, "progress gets opened_at")
        let home = ServerConfig(baseURL: URL(string: "http://192.168.1.2:8765")!, token: "t",
                                addresses: [URL(string: "http://192.168.1.2:8765")!, URL(string: "http://mac.tail:8765")!])
        let viaTailscale = ServerConfig(baseURL: URL(string: "http://mac.tail:8765")!, token: "t")
        let office = ServerConfig(baseURL: URL(string: "http://10.0.0.9:8765")!, token: "t")
        check(home.isSameServer(as: viaTailscale) && !home.isSameServer(as: office), "same server means a shared address")
        check([0, 1, 2, 3, 9].map { LibrarySchemeHandler.recoveryDelay(afterFailures: $0) / 1_000_000_000 } == [10, 30, 60, 300, 300],
              "offline probes back off from 10 s to every 5 minutes")
        check(LibrarySchemeHandler.isLibraryPage(URL(string: "library://app/api/books")!), "library pages stay in the web view")
        check(["https://evil.example/x", "http://192.168.1.2/", "javascript:alert(1)", "file:///etc/passwd"]
            .allSatisfy { !LibrarySchemeHandler.isLibraryPage(URL(string: $0)!) }, "other sites never load in the web view")
        check([200, 204, 400, 404].allSatisfy { LibrarySchemeHandler.isProgressSettled(status: $0) }, "accepted or hopeless progress leaves the queue")
        check([401, 403, 408, 429, 500, 503].allSatisfy { !LibrarySchemeHandler.isProgressSettled(status: $0) }, "403 and 5xx keep queued progress")
        let coauthored: [String: Any] = ["authors": [["name": "Marvin Karlins"], ["name": "Joe Navarro"]]]
        check(OfflineResponder.names(coauthored, author: "joe  navarro"), "offline author filter matches a co-author")
        check(!OfflineResponder.names(["author": "Joe Navarrow"], author: "Navarro Joe"), "offline author filter rejects others")
    }

    static func checkDownloads(store: OfflineStore, bookIDs: [Int]) async {
        let online = ServerClient(config: ServerConfig(baseURL: URL(string: "http://127.0.0.1:8765")!, token: ""))
        let downloader = BookDownloader(client: online, store: store)
        for id in bookIDs {
            let started = Date()
            await downloader.download(bookID: id)
            let seconds = Int(Date().timeIntervalSince(started))
            check(store.isDownloaded(id), "download book \(id) (\(seconds)s, \(store.sizeOfBook(id) / 1024) KB) \(downloader.status?.error ?? "")")
            downloader.dismissError()
        }
        let handler = LibrarySchemeHandler(client: online, store: store)
        for path in ["/", "/vendor/pdf.min.js"] {
            let response = await handler.respond(to: ProxyRequest(method: "GET", pathAndQuery: path))
            check(response.status == 200, "online shell \(path)")
        }
    }

    static func checkOffline(store: OfflineStore, epubID: Int, pdfID: Int) async {
        let dead = ServerClient(config: ServerConfig(baseURL: URL(string: "http://127.0.0.1:1")!, token: ""))
        let handler = LibrarySchemeHandler(client: dead, store: store)
        func get(_ path: String) async -> ProxyResponse {
            await handler.respond(to: ProxyRequest(method: "GET", pathAndQuery: path))
        }
        check((await get("/")).status == 200, "offline page shell")
        check((await get("/index.html")).status == 200, "offline /index.html")
        let shelf = (try? JSONSerialization.jsonObject(with: (await get("/api/books?q=&page=1")).body)) as? [String: Any]
        let ids = Set(((shelf?["items"] as? [[String: Any]]) ?? []).compactMap { ($0["id"] as? NSNumber)?.intValue })
        check(ids == [epubID, pdfID], "offline shelf lists downloaded books")
        let resume = (try? JSONSerialization.jsonObject(with: (await get("/api/books/\(epubID)/read")).body)) as? [String: Any]
        check(resume?["ok"] as? Bool == true, "offline resume chapter")
        check((await get("/api/books/\(epubID)/read?chapter=1")).status == 200, "offline chapter 1")
        check((await get("/api/books/\(pdfID)/read")).status == 200, "offline PDF read")
        check((await get("/api/books/\(pdfID)/pdf_layout")).status == 200, "offline PDF layout")
        let page = await get("/api/books/\(pdfID)/pdf_page/3?v=whatever")
        check(page.status == 200 && page.contentType.contains("jpeg"), "offline PDF page image")
        check((await get("/api/books/\(pdfID)/pdf_text/3")).status == 200, "offline PDF text")
        check((await get("/api/stats")).status == 503, "offline uncached → 503")
        let progress = ProxyRequest(method: "POST", pathAndQuery: "/api/books/\(epubID)/progress",
                                    body: Data(#"{"chapter_idx":1,"offset":0.5}"#.utf8))
        let saved = await handler.respond(to: progress)
        check(saved.status == 200 && store.pendingProgress().contains { $0.bookID == epubID }, "offline progress queued")
        let resumed = (try? JSONSerialization.jsonObject(with: (await get("/api/books/\(epubID)/read")).body)) as? [String: Any]
        check(resumed?["current_chapter"] as? Int == 1, "offline resume follows local progress")
        store.clearPendingProgress(epubID)  // never replay test progress into the real library
    }

    /// The first address is dead; the probe must switch to the live one and requests must then go there.
    static func checkAddressFailover() async {
        let dead = URL(string: "http://127.0.0.1:1")!
        let live = URL(string: "http://127.0.0.1:8765")!
        let client = ServerClient(config: ServerConfig(baseURL: live, token: "", addresses: [dead, live]))
        check(client.activeBaseURL == dead, "starts on the first address")
        let isReachable = await client.probe()
        check(isReachable && client.activeBaseURL == live, "probe fails over to the live address")
        check((try? await client.get("/api/stats"))?.status == 200, "requests use the live address")
        let lan = await lanURL()
        check(lan != nil, "server reports a LAN address")
        let lanFirst = ServerClient(config: ServerConfig(baseURL: live, token: "", addresses: [lan ?? dead, live]))
        let lanReachable = await lanFirst.probe()
        check(lanReachable && lanFirst.activeBaseURL == lan, "probe needs no token and prefers the first live address")
        check((try? await lanFirst.get("/api/stats"))?.status == 403, "requests still need the token")
        check(lanFirst.config.addresses == [lan ?? dead, live], "probe never changes the saved addresses")
        let reported = await client.fetchReportedAddresses()
        check(reported?.isEmpty == false, "server reports its addresses")
        check(lanFirst.addAddresses(reported ?? []) == 0 && lanFirst.addAddresses([dead]) == 1, "sync adds only new addresses")
        lanFirst.removeAddress(lan ?? dead)
        check(!lanFirst.config.addresses.contains(lan ?? dead) && lanFirst.activeBaseURL != lan, "removing the active address moves off it")
        let single = ServerConfig(baseURL: live, token: "")
        check(single.removing(live).addresses == [live], "the last address cannot be removed")
        let adder = ServerClient(config: ServerConfig(baseURL: live, token: ""))
        let localhost = URL(string: "http://localhost:8765")!
        check(await adder.addVerifiedAddress(live) == .alreadyKnown, "typed address already listed is refused")
        check(await adder.addVerifiedAddress(dead) == .unreachable && adder.config.addresses == [live], "dead typed address is not added")
        check(await adder.addVerifiedAddress(lan ?? dead) == .tokenRejected && adder.config.addresses == [live], "address that rejects the token is not added")
        check(await adder.addVerifiedAddress(localhost) == .added && adder.config.addresses == [live, localhost], "verified typed address is added")
        let none = ServerClient(config: ServerConfig(baseURL: dead, token: ""))
        check(!(await none.probe()), "probe reports no address answering")
    }

    /// The LAN address the local server reports first in `/api/connection`.
    static func lanURL() async -> URL? {
        let client = ServerClient(config: ServerConfig(baseURL: URL(string: "http://127.0.0.1:8765")!, token: ""))
        let body = (try? await client.get("/api/connection"))?.body ?? Data()
        let json = (try? JSONSerialization.jsonObject(with: body)) as? [String: Any]
        return ((json?["addresses"] as? [String])?.first).flatMap(URL.init(string:))
    }

    /// A book read online (not downloaded) is cached on the way through, listed as partial offline, and evicted.
    static func checkReadThrough(pdfID: Int) async {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("library-readthrough-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: root) }
        let store = OfflineStore(root: root)
        let online = LibrarySchemeHandler(
            client: ServerClient(config: ServerConfig(baseURL: URL(string: "http://127.0.0.1:8765")!, token: "")),
            store: store)
        for path in ["/assets/js/main.js", "/api/books/\(pdfID)", "/api/books/\(pdfID)/pdf_page/2?v=x"] {
            let response = await online.respond(to: ProxyRequest(method: "GET", pathAndQuery: path))
            check(response.status == 200, "online \(path)")
        }
        let offline = LibrarySchemeHandler(
            client: ServerClient(config: ServerConfig(baseURL: URL(string: "http://127.0.0.1:1")!, token: "")),
            store: store)
        func get(_ path: String) async -> ProxyResponse {
            await offline.respond(to: ProxyRequest(method: "GET", pathAndQuery: path))
        }
        check((await get("/assets/js/main.js")).status == 200, "offline /assets script")
        let shelf = (try? JSONSerialization.jsonObject(with: (await get("/api/books?q=")).body)) as? [String: Any]
        let items = (shelf?["items"] as? [[String: Any]]) ?? []
        check(items.count == 1 && items.first?["offline_partial"] as? Bool == true, "offline shelf lists partial book")
        check((await get("/api/books/\(pdfID)/pdf_page/2")).status == 200, "offline page read online before")
        check((await get("/api/books/\(pdfID)/pdf_page/3")).status == 503, "offline page never read → 503")
        store.evictReadThrough(limit: 0)
        check(store.partialDetails().isEmpty && store.readThroughSize() == 0, "eviction removes cached books")
    }

    /// A rejected replay (403 after the token was replaced) must keep the queue and be tried again, not drop it.
    static func checkProgressKeptWhenRejected() async {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent("library-selftest-reject-\(UUID().uuidString)")
        defer { try? FileManager.default.removeItem(at: root) }
        let store = OfflineStore(root: root)
        store.queueProgress(Data(#"{"chapter_idx":3,"opened_at":1000}"#.utf8), bookID: 5)
        StubServer.progressStatus = 403
        StubServer.progressPosts = 0
        let client = ServerClient(config: ServerConfig(baseURL: URL(string: "http://stub.invalid")!, token: "old"),
                                  protocolClasses: [StubServer.self])
        let handler = LibrarySchemeHandler(client: client, store: store)
        _ = await handler.respond(to: ProxyRequest(method: "GET", pathAndQuery: "/api/stats"))
        for _ in 0..<50 where StubServer.progressPosts == 0 { try? await Task.sleep(nanoseconds: 100_000_000) }
        try? await Task.sleep(nanoseconds: 300_000_000)
        check(StubServer.progressPosts >= 1 && !store.pendingProgress().isEmpty, "a 403 keeps the queued progress")
        StubServer.progressStatus = 200
        _ = await handler.respond(to: ProxyRequest(method: "GET", pathAndQuery: "/api/stats"))
        for _ in 0..<50 where !store.pendingProgress().isEmpty { try? await Task.sleep(nanoseconds: 100_000_000) }
        check(store.pendingProgress().isEmpty, "the next answer from the server replays it once it is accepted")
    }

    /// Replays a queued save for a book id that does not exist, so the server accepts it and changes nothing.
    static func checkProgressReplay(store: OfflineStore) async {
        let missingBook = 999_999_999
        store.queueProgress(Data(#"{"chapter_idx":0,"opened_at":1000}"#.utf8), bookID: missingBook)
        let online = ServerClient(config: ServerConfig(baseURL: URL(string: "http://127.0.0.1:8765")!, token: ""))
        let handler = LibrarySchemeHandler(client: online, store: store)
        _ = await handler.respond(to: ProxyRequest(method: "GET", pathAndQuery: "/api/stats"))
        for _ in 0..<50 where !store.pendingProgress().isEmpty { try? await Task.sleep(nanoseconds: 100_000_000) }
        check(store.pendingProgress().isEmpty, "queued progress replayed when back online")
    }
}

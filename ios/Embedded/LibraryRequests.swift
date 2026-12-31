import Foundation
import Network
import UIKit

/// Sends requests to the library server for a book that is open in KOReader, whose code cannot be called back.
/// It uses the server that was connected on the library page. `post` returns at once; the caller asks for the answer
/// with `takeAnswer`.
@MainActor
final class LibraryRequests {
    static let shared = LibraryRequests()

    /// Why a request has no answer from the server; the names are part of the interface to KOReader.
    private enum Failure: String, Error {
        case notConnected = "NOT_CONNECTED"
        case unreachable = "UNREACHABLE"
        case timeout = "TIMEOUT"
    }

    /// Answers nobody came for, because the book was closed meanwhile, are dropped beyond this number.
    private static let maxWaitingAnswers = 16
    private static let booksFolder = "Books/my-smart-library"

    private var lastID: Int32 = 0
    private var answers: [(id: Int32, json: String)] = []
    private var downloadStates: [Int32: [String: Any]] = [:]
    private var downloadTasks: [Int32: Task<Void, Never>] = [:]
    private var client: ServerClient?
    /// Another network may need another address, so the server is looked for again before the next request.
    private var needsProbe = true
    private let pathMonitor = NWPathMonitor()

    private init() {
        pathMonitor.pathUpdateHandler = { [weak self] _ in
            Task { @MainActor in
                self?.needsProbe = true
                self?.client?.onNetworkChange()
            }
        }
        pathMonitor.start(queue: .main)
    }

    /// Sends `body` as JSON and returns the number under which the answer can be taken.
    func post(path: String, body: String) -> Int32 {
        let request = ProxyRequest(method: "POST", pathAndQuery: path, body: Data(body.utf8),
                                   headers: ["Content-Type": "application/json"])
        return enqueue(request)
    }

    /// Sends a GET request and returns the number under which the answer can be taken.
    func get(path: String) -> Int32 {
        enqueue(ProxyRequest(method: "GET", pathAndQuery: path))
    }

    private func enqueue(_ request: ProxyRequest) -> Int32 {
        lastID += 1
        let id = lastID
        let endBackgroundWork = Self.beginBackgroundWork()
        Task {
            defer { endBackgroundWork() }
            answers.append((id, Self.json(await send(request))))
            if answers.count > Self.maxWaitingAnswers { answers.removeFirst() }
        }
        return id
    }

    /// The last progress is sent while the app leaves the screen, where iOS would stop it at once. Returns the action
    /// for the end of the work; iOS ends an app that does not call it when the time is up.
    private static func beginBackgroundWork() -> @MainActor () -> Void {
        var task = UIBackgroundTaskIdentifier.invalid
        let end: @MainActor () -> Void = {
            UIApplication.shared.endBackgroundTask(task)
            task = .invalid
        }
        task = UIApplication.shared.beginBackgroundTask { MainActor.assumeIsolated { end() } }
        return end
    }

    /// `{"status", "body"}` or `{"failure"}` as JSON, once; nil while the answer is not there.
    func takeAnswer(_ id: Int32) -> String? {
        guard let index = answers.firstIndex(where: { $0.id == id }) else { return nil }
        return answers.remove(at: index).json
    }

    /// Downloads a library book into `Books/my-smart-library/<bookID>.<format>` and saves its `custom_metadata.lua`.
    func downloadBook(bookID: Int, formatName: String, title: String, author: String) -> Int32 {
        lastID += 1
        let id = lastID
        downloadStates[id] = ["status": "downloading", "progress": 0]
        let endBackgroundWork = Self.beginBackgroundWork()
        UIApplication.shared.isIdleTimerDisabled = true  // a locked phone would stop the download
        downloadTasks[id] = Task {
            await runDownload(id: id, bookID: bookID, formatName: formatName, title: title, author: author)
            UIApplication.shared.isIdleTimerDisabled = !downloadTasks.isEmpty
            endBackgroundWork()
        }
        return id
    }

    /// Live download status JSON; removes the entry once it reaches a terminal state.
    func pollDownload(_ id: Int32) -> String? {
        guard let state = downloadStates[id] else { return nil }
        if (state["status"] as? String) != "downloading" {
            downloadStates.removeValue(forKey: id)
            downloadTasks.removeValue(forKey: id)
        }
        return Self.encodeJSON(state)
    }

    func cancelDownload(_ id: Int32) {
        downloadTasks.removeValue(forKey: id)?.cancel()
        downloadStates[id] = ["status": "cancelled"]
    }

    private func runDownload(id: Int32, bookID: Int, formatName: String, title: String, author: String) async {
        defer { downloadTasks.removeValue(forKey: id) }
        guard let client = currentClient() else {
            downloadStates[id] = ["status": "error", "error": "尚未连接书库服务器"]
            return
        }
        if needsProbe {
            guard await client.probe() else {
                downloadStates[id] = ["status": "error", "error": "无法连接书库服务器"]
                return
            }
            needsProbe = false
        }
        guard let format = KoreaderFormat(rawValue: formatName.lowercased()) else {
            downloadStates[id] = ["status": "error", "error": "暂不支持 \(formatName.uppercased()) 格式"]
            return
        }
        let documents = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        let store = KoreaderBookStore(folder: documents.appendingPathComponent(Self.booksFolder, isDirectory: true))
        if let existing = store.existingFile(bookID) {
            saveMetadata(store: store, bookID: bookID, title: title, author: author)
            downloadStates[id] = ["status": "ok", "path": existing.path]
            return
        }
        saveMetadata(store: store, bookID: bookID, title: title, author: author)
        do {
            let (tmpFile, httpStatus) = try await client.download("/api/books/\(bookID)/download") { [weak self] fraction in
                let pct = max(0, min(100, Int(fraction * 100)))
                Task { @MainActor in
                    if (self?.downloadStates[id]?["status"] as? String) == "downloading" {
                        self?.downloadStates[id] = ["status": "downloading", "progress": pct]
                    }
                }
            }
            defer { try? FileManager.default.removeItem(at: tmpFile) }
            try Task.checkCancellation()
            guard httpStatus == 200 else {
                downloadStates[id] = ["status": "error", "error": "服务器返回 \(httpStatus)"]
                return
            }
            let target = try store.add(tmpFile, bookID: bookID, format: format)
            downloadStates[id] = ["status": "ok", "path": target.path]
        } catch is CancellationError {
            downloadStates[id] = ["status": "cancelled"]
        } catch {
            if (downloadStates[id]?["status"] as? String) != "cancelled" {
                downloadStates[id] = ["status": "error", "error": error.localizedDescription]
            }
        }
    }

    private func saveMetadata(store: KoreaderBookStore, bookID: Int, title: String, author: String) {
        let trimmedTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedTitle.isEmpty else { return }
        let authors = author
            .components(separatedBy: CharacterSet(charactersIn: "\n,，"))
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        try? store.saveInfo(KoreaderBookInfo(title: trimmedTitle, authors: authors), bookID: bookID)
    }

    private func send(_ request: ProxyRequest) async -> Result<ProxyResponse, Failure> {
        guard let client = currentClient() else { return .failure(.notConnected) }
        if needsProbe {
            guard await client.probe() else { return .failure(.unreachable) }
            needsProbe = false
        }
        do {
            return .success(try await client.send(request))
        } catch let error as URLError where error.code == .timedOut {
            NSLog("No answer in time: path=%@", request.path)
            needsProbe = true  // the server may be gone
            return .failure(.timeout)
        } catch {
            NSLog("Request failed, looking for the server again: path=%@ error=%@", request.path, error.localizedDescription)
        }
        needsProbe = true
        guard await client.probe(), let response = try? await client.send(request) else {
            return .failure(.unreachable)
        }
        needsProbe = false
        return .success(response)
    }

    /// Nil before the user has connected to a server on the library page.
    private func currentClient() -> ServerClient? {
        guard let config = ServerConfigStore.load() else { return nil }
        if client?.config != config {
            client = ServerClient(config: config)
            needsProbe = true
        }
        return client
    }

    private static func json(_ result: Result<ProxyResponse, Failure>) -> String {
        let answer: [String: Any] = switch result {
        case let .success(response): ["status": response.status, "body": String(decoding: response.body, as: UTF8.self)]
        case let .failure(failure): ["failure": failure.rawValue]
        }
        return encodeJSON(answer)
    }

    private static func encodeJSON(_ object: [String: Any]) -> String {
        // Numbers and valid UTF-8 text can always be written as JSON
        return String(decoding: (try? JSONSerialization.data(withJSONObject: object)) ?? Data("{}".utf8), as: UTF8.self)
    }
}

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

    private var lastID: Int32 = 0
    private var answers: [(id: Int32, json: String)] = []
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
        lastID += 1
        let id = lastID
        let request = ProxyRequest(method: "POST", pathAndQuery: path, body: Data(body.utf8),
                                   headers: ["Content-Type": "application/json"])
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
        // Numbers and valid UTF-8 text can always be written as JSON
        return String(decoding: (try? JSONSerialization.data(withJSONObject: answer)) ?? Data("{}".utf8), as: UTF8.self)
    }
}

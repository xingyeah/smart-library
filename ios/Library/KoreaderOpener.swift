import Foundation

/// How the library reaches the KOReader it runs in.
struct KoreaderHandover {
    let books: KoreaderBookStore
    /// Leaves the library and opens the file in KOReader.
    let open: @MainActor (URL) -> Void
}

/// Downloads the original book file, unless it is there already, and opens it in KOReader.
@MainActor
final class KoreaderOpener: ObservableObject {
    enum OpenError: LocalizedError {
        case http(status: Int)
        case badDetail
        case unsupportedFormat(String)
        var errorDescription: String? {
            switch self {
            case let .http(status): "服务器返回 \(status)"
            case .badDetail: "书籍信息无法识别"
            case let .unsupportedFormat(name): "暂不支持 \(name.uppercased()) 格式"
            }
        }
    }

    private static let progressSteps = 100

    @Published private(set) var status: BookDownloader.Status?
    var isAvailable: Bool { handover != nil }

    private let client: ServerClient
    private let handover: KoreaderHandover?

    /// Without a `handover`, as in the app of its own, there is no KOReader to open a book in.
    init(client: ServerClient, handover: KoreaderHandover?) {
        self.client = client
        self.handover = handover
    }

    func dismissError() { status = nil }

    func open(bookID: Int) {
        guard let handover, status == nil || status?.error != nil else { return }
        if let file = handover.books.existingFile(bookID) {
            status = nil
            handover.open(file)
            return
        }
        status = BookDownloader.Status(title: "准备下载…", done: 0, total: Self.progressSteps)
        Task {
            do {
                let file = try await download(bookID, to: handover.books)
                status = nil
                handover.open(file)
            } catch {
                NSLog("Book for KOReader failed: bookId=%d error=%@", bookID, error.localizedDescription)
                status?.error = "下载失败：\(error.localizedDescription)"
            }
        }
    }

    private func download(_ bookID: Int, to books: KoreaderBookStore) async throws -> URL {
        let detail = try await fetchDetail(bookID)
        let formatName = detail["primary_format"] as? String ?? ""
        guard let format = KoreaderFormat(rawValue: formatName.lowercased()) else {
            throw OpenError.unsupportedFormat(formatName)
        }
        if let title = detail["title"] as? String { status?.title = title }
        // The title first, so that KOReader never sees the book without it
        saveInfo(detail, bookID: bookID, to: books)
        let (file, httpStatus) = try await client.download("/api/books/\(bookID)/download") { [weak self] fraction in
            Task { @MainActor in self?.status?.done = Int(fraction * Double(Self.progressSteps)) }
        }
        defer { try? FileManager.default.removeItem(at: file) }  // already moved when all went well
        guard httpStatus == 200 else { throw OpenError.http(status: httpStatus) }
        return try books.add(file, bookID: bookID, format: format)
    }

    private func fetchDetail(_ bookID: Int) async throws -> [String: Any] {
        let response = try await client.get("/api/books/\(bookID)")
        guard response.status == 200 else { throw OpenError.http(status: response.status) }
        guard let detail = (try? JSONSerialization.jsonObject(with: response.body)) as? [String: Any] else {
            throw OpenError.badDetail
        }
        return detail
    }

    /// A missing title is no reason not to open the book.
    private func saveInfo(_ detail: [String: Any], bookID: Int, to books: KoreaderBookStore) {
        guard let info = KoreaderBookInfo(detail: detail) else { return }
        do { try books.saveInfo(info, bookID: bookID) } catch {
            NSLog("Could not save the title for KOReader: bookId=%d error=%@", bookID, error.localizedDescription)
        }
    }
}

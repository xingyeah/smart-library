import Foundation

/// The book formats of the library that KOReader is offered. The raw value is the server's `primary_format` and the
/// file extension.
enum KoreaderFormat: String, CaseIterable {
    case pdf, epub

    /// A PDF may have other bytes in front of its header, an EPUB (a ZIP file) may not.
    private var headerSize: Int { self == .pdf ? 1024 : 4 }
    private var magic: Data { self == .pdf ? Data("%PDF-".utf8) : Data([0x50, 0x4B, 0x03, 0x04]) }

    /// Whether `file` exists and starts like a file of this format.
    func matches(_ file: URL) -> Bool {
        guard let handle = try? FileHandle(forReadingFrom: file) else { return false }
        defer { try? handle.close() }
        guard let header = try? handle.read(upToCount: headerSize) else { return false }
        return header.range(of: magic) != nil
    }
}

/// The title and authors KOReader shows for a book. It reads them from `custom_metadata.lua` in the folder of its
/// settings for the book, where they take precedence over what the book says about itself.
struct KoreaderBookInfo {
    let title: String
    let authors: [String]

    init(title: String, authors: [String]) {
        self.title = title
        self.authors = authors
    }

    /// Reads the answer of `/api/books/<id>`; nil when it names no title.
    init?(detail: [String: Any]) {
        title = (detail["title"] as? String ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        authors = (detail["authors"] as? [[String: Any]] ?? [])
            .compactMap { ($0["name"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        if title.isEmpty { return nil }
    }

    /// KOReader runs this file as a script, so everything that comes from the server has to be quoted.
    var lua: String {
        var lines = ["return {", "    [\"custom_props\"] = {", "        [\"title\"] = \(Self.quote(title)),"]
        // KOReader expects one author per line
        if !authors.isEmpty { lines.append("        [\"authors\"] = \(Self.quote(authors.joined(separator: "\n"))),") }
        // The properties of the book itself; KOReader fails to reset a title when the table is missing
        lines += ["    },", "    [\"doc_props\"] = {},", "}", ""]
        return lines.joined(separator: "\n")
    }

    private static func quote(_ text: String) -> String {
        var quoted = "\""
        for scalar in text.unicodeScalars {
            switch scalar {
            case "\"", "\\": quoted += "\\\(scalar)"
            // Three digits, so that a digit that follows is not taken for a part of the code
            case _ where scalar.value < 0x20: quoted += String(format: "\\%03d", scalar.value)
            default: quoted.unicodeScalars.append(scalar)
            }
        }
        return quoted + "\""
    }
}

/// The original book files for KOReader, `<folder>/<bookId>.<format>`. Files are checked before they get their final
/// name, so an interrupted download never leaves a broken book.
struct KoreaderBookStore {
    enum StoreError: LocalizedError {
        case notABook(KoreaderFormat)
        var errorDescription: String? {
            switch self {
            case let .notABook(format): "下载的文件不是有效 \(format.rawValue.uppercased())"
            }
        }
    }

    let folder: URL

    private func file(_ bookID: Int, _ format: KoreaderFormat) -> URL {
        folder.appendingPathComponent("\(bookID).\(format.rawValue)")
    }

    /// The file of the book if it is there and not damaged.
    func existingFile(_ bookID: Int) -> URL? {
        KoreaderFormat.allCases.first { $0.matches(file(bookID, $0)) }.map { file(bookID, $0) }
    }

    /// Moves a downloaded file to its place and returns that.
    func add(_ download: URL, bookID: Int, format: KoreaderFormat) throws -> URL {
        guard format.matches(download) else { throw StoreError.notABook(format) }
        let target = file(bookID, format)
        let files = FileManager.default
        try files.createDirectory(at: folder, withIntermediateDirectories: true)
        if files.fileExists(atPath: target.path) { try files.removeItem(at: target) }
        try files.moveItem(at: download, to: target)
        return target
    }

    /// Saves the title, unless the book has one already (possibly changed in KOReader).
    func saveInfo(_ info: KoreaderBookInfo, bookID: Int) throws {
        // `<bookId>.sdr` is the folder in which KOReader keeps its settings for the book
        let settings = folder.appendingPathComponent("\(bookID).sdr", isDirectory: true)
        let target = settings.appendingPathComponent("custom_metadata.lua")
        guard !FileManager.default.fileExists(atPath: target.path) else { return }
        try FileManager.default.createDirectory(at: settings, withIntermediateDirectories: true)
        try Data(info.lua.utf8).write(to: target, options: .atomic)
    }
}

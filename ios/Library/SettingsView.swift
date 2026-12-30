import SwiftUI

/// Server addresses and downloaded books, opened from the ⚙️ button the page shows inside the app.
struct SettingsView: View {
    @EnvironmentObject private var model: AppModel
    @Environment(\.dismiss) private var dismiss
    @State private var books: [DownloadedBook] = []
    @State private var readThroughBytes: Int64 = 0

    struct DownloadedBook: Identifiable {
        let id: Int
        let title: String
        let bytes: Int64
    }

    var body: some View {
        NavigationStack {
            List {
                if let connection = model.connection { ServerSection(connection: connection) }
                Section {
                    Button("清除阅读缓存（\(Self.format(readThroughBytes))）") {
                        model.store.clearReadThrough()
                        reload()
                    }
                    .disabled(readThroughBytes == 0)
                } footer: {
                    Text("在线读过的内容会自动缓存，断网时可接着读；超过 \(Self.format(OfflineStore.readThroughLimit)) 先删最久没读的书。")
                }
                Section {
                    if books.isEmpty { Text("在书籍详情的 ⋯ 菜单里选「下载离线」").foregroundStyle(.secondary) }
                    ForEach(books) { book in
                        HStack {
                            Text(book.title).lineLimit(1)
                            Spacer()
                            Text(Self.format(book.bytes)).foregroundStyle(.secondary)
                        }
                    }
                    .onDelete(perform: remove)
                } header: {
                    Text("已下载（\(books.count) 本，\(totalSize)）")
                } footer: {
                    if let version = Self.version { Text(version).padding(.top, 16) }
                }
            }
            .navigationTitle("设置")
            .toolbar { Button("完成") { dismiss() } }
            .onAppear(perform: reload)
        }
    }

    private var totalSize: String { Self.format(books.reduce(0) { $0 + $1.bytes }) }

    /// The version of the app this runs in, which may be KOReader.
    private static var version: String? {
        let info = Bundle.main.infoDictionary
        guard let name = info?["CFBundleShortVersionString"], let build = info?["CFBundleVersion"] else { return nil }
        return "版本 \(name) (\(build))"
    }

    private func reload() {
        let store = model.store
        readThroughBytes = store.readThroughSize()
        books = store.details().compactMap { detail in
            guard let id = (detail["id"] as? NSNumber)?.intValue else { return nil }
            return DownloadedBook(id: id, title: detail["title"] as? String ?? "第 \(id) 本书", bytes: store.sizeOfBook(id))
        }
    }

    private func remove(at offsets: IndexSet) {
        for index in offsets {
            let id = books[index].id
            if let downloader = model.connection?.downloader {
                downloader.remove(bookID: id)
            } else {
                model.store.removeBook(id)
            }
        }
        reload()
    }

    private static let sizeFormatter: ByteCountFormatter = {
        let formatter = ByteCountFormatter()
        formatter.countStyle = .memory
        // "0 KB" instead of "Zero KB"
        formatter.allowsNonnumericFormatting = false
        formatter.allowedUnits = [.useKB, .useMB, .useGB]
        return formatter
    }()

    private static func format(_ bytes: Int64) -> String { sizeFormatter.string(fromByteCount: bytes) }
}

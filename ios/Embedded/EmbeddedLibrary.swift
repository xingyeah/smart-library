import SwiftUI
import UIKit

/// The library as a column of KOReader. It covers KOReader's screen instead of replacing it, and is kept while KOReader
/// is in front, so it reopens where it was left. KOReader calls it through `KoreaderInterface.swift`.
@MainActor
final class EmbeddedLibrary {
    static let shared = EmbeddedLibrary()

    /// Book numbers are only recognized in a folder of this name, see librarytranslate.koplugin.
    private static let booksFolder = "Books/my-smart-library"
    /// How long one turn of the run loop may wait; scrolling needs its own mode to run in between.
    private static let runLoopTurn: CFTimeInterval = 0.004

    private(set) var isShown = false
    private var bookToOpen: URL?

    private lazy var controller: UIViewController = {
        let documents = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        let books = KoreaderBookStore(folder: documents.appendingPathComponent(Self.booksFolder, isDirectory: true))
        let model = AppModel(koreader: KoreaderHandover(books: books) { [weak self] file in
            self?.bookToOpen = file
            self?.close()
        })
        let view = EmbeddedRootView(onShowShelf: { [weak self] in self?.close() }).environmentObject(model)
        let controller = UIHostingController(rootView: view)
        // With .fullScreen, UIKit would take KOReader's own view out of the window meanwhile
        controller.modalPresentationStyle = .overFullScreen
        return controller
    }()

    /// Returns at once; false when there is no window to show the library in.
    func show() -> Bool {
        guard !isShown else { return true }
        guard let presenter = Self.topViewController() else {
            NSLog("No view controller to show the library")
            return false
        }
        bookToOpen = nil
        isShown = true
        presenter.present(controller, animated: false)
        return true
    }

    /// Runs the user interface until the library is closed. KOReader rests meanwhile: its own loop would leave the
    /// library only short moments in between. Returns the book the user wants to read in KOReader, if any.
    func waitUntilClosed() -> URL? {
        while isShown {
            autoreleasepool {
                _ = CFRunLoopRunInMode(.defaultMode, Self.runLoopTurn, true)
                _ = CFRunLoopRunInMode(CFRunLoopMode(RunLoop.Mode.tracking.rawValue as CFString), 0, true)
            }
        }
        defer { bookToOpen = nil }
        return bookToOpen
    }

    private func close() {
        controller.dismiss(animated: false) { self.isShown = false }
    }

    private static func topViewController() -> UIViewController? {
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let windows = scenes.flatMap(\.windows)
        var top = (windows.first(where: \.isKeyWindow) ?? windows.first)?.rootViewController
        while let presented = top?.presentedViewController { top = presented }
        return top
    }
}

private struct EmbeddedRootView: View {
    private static let barHeight: CGFloat = 44

    let onShowShelf: () -> Void
    @EnvironmentObject private var model: AppModel

    var body: some View {
        VStack(spacing: 0) {
            if !model.isReaderOpen { bar }
            RootView()
        }
        .background(RootView.pageBackground.ignoresSafeArea())
        .preferredColorScheme(.dark)
        // The scene phase that RootView watches only changes in an app that is SwiftUI from the start
        .onReceive(NotificationCenter.default.publisher(for: UIApplication.willEnterForegroundNotification)) { _ in
            Task { await model.refreshConnection() }
        }
    }

    private var bar: some View {
        HStack(spacing: 24) {
            Button("书架", action: onShowShelf).foregroundStyle(.secondary)
            Text("图书馆").bold().accessibilityAddTraits(.isHeader)
            Spacer()
        }
        .font(.title3)
        .buttonStyle(.plain)
        .padding(.horizontal, 20)
        .frame(height: Self.barHeight)
    }
}

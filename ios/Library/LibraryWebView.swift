import Combine
import SwiftUI
import WebKit

/// The library's own web page, loaded through `LibrarySchemeHandler`. The page talks back over the `library`
/// message handler: `{action: "download" | "remove", bookId}`, `{action: "settings"}` and `{action: "ready"}` once
/// its scripts have run; inside KOReader also `{action: "openInKoreader", bookId}`, `{action: "readerOpen"}` and
/// `{action: "readerClose"}`.
struct LibraryWebView: UIViewRepresentable {
    let connection: Connection
    let store: OfflineStore
    let onOpenSettings: () -> Void
    /// Called once the page has drawn (its `ready` message), or when it failed to load and shows WebKit's error.
    let onPageReady: () -> Void
    let onReaderChange: (Bool) -> Void

    func makeCoordinator() -> Coordinator {
        let coordinator = Coordinator(connection: connection, store: store, onOpenSettings: onOpenSettings)
        coordinator.onPageReady = onPageReady
        coordinator.onReaderChange = onReaderChange
        return coordinator
    }

    func makeUIView(context: Context) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.setURLSchemeHandler(connection.schemeHandler, forURLScheme: LibrarySchemeHandler.scheme)
        configuration.userContentController.add(context.coordinator, name: Coordinator.messageName)
        configuration.allowsInlineMediaPlayback = true
        let webView = WKWebView(frame: .zero, configuration: configuration)
        webView.isOpaque = false
        webView.backgroundColor = .clear
        webView.navigationDelegate = context.coordinator
        webView.uiDelegate = context.coordinator
        // WebKit's own back swipe previews a stale snapshot for same-page history, so the page closes its top layer itself
        let edgeSwipe = UIScreenEdgePanGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.handleEdgeSwipe(_:)))
        edgeSwipe.edges = .left
        webView.addGestureRecognizer(edgeSwipe)
        #if DEBUG
        webView.isInspectable = true
        #endif
        context.coordinator.webView = webView
        context.coordinator.installOfflineScript()
        webView.load(URLRequest(url: LibrarySchemeHandler.startURL))
        return webView
    }

    func updateUIView(_ webView: WKWebView, context: Context) {}

    static func dismantleUIView(_ webView: WKWebView, coordinator: Coordinator) {
        webView.configuration.userContentController.removeScriptMessageHandler(forName: Coordinator.messageName)
    }

    @MainActor
    final class Coordinator: NSObject, WKScriptMessageHandler, WKNavigationDelegate, WKUIDelegate {
        static let messageName = "library"
        static let edgeSwipeMinDistance: CGFloat = 60
        /// A page that loaded but never says `ready` (an error page from the server) still gets shown after this.
        private static let readyFallbackDelay: UInt64 = 3_000_000_000

        weak var webView: WKWebView?
        var onPageReady: (() -> Void)?
        var onReaderChange: ((Bool) -> Void)?
        private let connection: Connection
        private let store: OfflineStore
        private let onOpenSettings: () -> Void
        private var offlineSubscription: AnyCancellable?

        init(connection: Connection, store: OfflineStore, onOpenSettings: @escaping () -> Void) {
            self.connection = connection
            self.store = store
            self.onOpenSettings = onOpenSettings
            super.init()
            connection.downloader.onLibraryChange = { [weak self] in self?.installOfflineScript() }
            // @Published emits before the property changes, so the script is built on the next main-queue turn
            offlineSubscription = connection.schemeHandler.$isOffline.dropFirst().removeDuplicates()
                .receive(on: DispatchQueue.main)
                .sink { [weak self] isOffline in
                    guard let self else { return }
                    self.installOfflineScript()
                    if !isOffline && self.connection.schemeHandler.isShowingFallback {
                        self.webView?.load(URLRequest(url: LibrarySchemeHandler.startURL))
                    }
                }
        }

        /// A link to another site (a news link in the briefing, a link inside a book) opens in the system browser: a
        /// page loaded here would sit next to the native bridge and could drive it.
        func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                     decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            guard let url = navigationAction.request.url, !LibrarySchemeHandler.isLibraryPage(url) else {
                decisionHandler(.allow)
                return
            }
            decisionHandler(.cancel)
            guard navigationAction.targetFrame?.isMainFrame != false || navigationAction.navigationType == .linkActivated,
                  ["http", "https", "mailto"].contains(url.scheme?.lowercased() ?? "") else { return }
            UIApplication.shared.open(url)
        }

        /// iOS ends the page's process when memory is short, more likely while KOReader is in front of the library
        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
            NSLog("Page process ended, loading the page again")
            onReaderChange?(false)
            webView.load(URLRequest(url: LibrarySchemeHandler.startURL))
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            Task { [weak self] in
                try? await Task.sleep(nanoseconds: Self.readyFallbackDelay)
                self?.onPageReady?()
            }
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            NSLog("Page load failed: %@", error.localizedDescription)
            onPageReady?()
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            NSLog("Page load failed before it started: %@", error.localizedDescription)
            onPageReady?()
        }

        // Without these WebKit drops the page's alert/confirm/prompt: confirm() returns false, so deleting a book did nothing
        func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo) async {
            await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
                let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
                alert.addAction(UIAlertAction(title: "好", style: .default) { _ in done.resume() })
                present(alert, from: webView) { done.resume() }
            }
        }

        func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                     initiatedByFrame frame: WKFrameInfo) async -> Bool {
            await withCheckedContinuation { (done: CheckedContinuation<Bool, Never>) in
                let alert = UIAlertController(title: nil, message: message, preferredStyle: .alert)
                alert.addAction(UIAlertAction(title: "取消", style: .cancel) { _ in done.resume(returning: false) })
                alert.addAction(UIAlertAction(title: "确定", style: .default) { _ in done.resume(returning: true) })
                present(alert, from: webView) { done.resume(returning: false) }
            }
        }

        func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                     initiatedByFrame frame: WKFrameInfo) async -> String? {
            await withCheckedContinuation { (done: CheckedContinuation<String?, Never>) in
                let alert = UIAlertController(title: nil, message: prompt, preferredStyle: .alert)
                alert.addTextField { $0.text = defaultText }
                alert.addAction(UIAlertAction(title: "取消", style: .cancel) { _ in done.resume(returning: nil) })
                alert.addAction(UIAlertAction(title: "确定", style: .default) { [weak alert] _ in
                    done.resume(returning: alert?.textFields?.first?.text ?? "")
                })
                present(alert, from: webView) { done.resume(returning: nil) }
            }
        }

        /// Shows the dialog over whatever is on top; calls `onNoPresenter` (the page's "cancel") when nothing can show it.
        private func present(_ alert: UIAlertController, from webView: WKWebView, onNoPresenter: () -> Void) {
            var top = webView.window?.rootViewController
            while let presented = top?.presentedViewController { top = presented }
            guard let top else {
                NSLog("No view controller to show a page dialog")
                onNoPresenter()
                return
            }
            top.present(alert, animated: true)
        }

        @objc func handleEdgeSwipe(_ gesture: UIScreenEdgePanGestureRecognizer) {
            guard gesture.state == .ended, gesture.translation(in: gesture.view).x > Self.edgeSwipeMinDistance else { return }
            webView?.evaluateJavaScript("window.libraryAppBack && window.libraryAppBack()")
        }

        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            // Only the library's own top page may use the bridge, never an embedded frame
            guard message.frameInfo.isMainFrame,
                  let pageURL = message.frameInfo.request.url, LibrarySchemeHandler.isLibraryPage(pageURL) else {
                NSLog("Ignored page message from outside the library page")
                return
            }
            guard let body = message.body as? [String: Any], let action = body["action"] as? String else {
                NSLog("Ignored page message without an action")
                return
            }
            let bookID = (body["bookId"] as? NSNumber)?.intValue
            switch (action, bookID) {
            case ("download", let id?): Task { await connection.downloader.download(bookID: id) }
            case ("remove", let id?): connection.downloader.remove(bookID: id)
            case ("settings", _): onOpenSettings()
            case ("reconnect", _):
                Task {
                    await connection.schemeHandler.checkServer()
                    webView?.load(URLRequest(url: LibrarySchemeHandler.startURL))
                }
            case ("openInKoreader", let id?): connection.koreaderOpener.open(bookID: id)
            case ("readerOpen", _): onReaderChange?(true)
            case ("readerClose", _): onReaderChange?(false)
            // The server can go offline during the first load, after the page took its user script
            case ("ready", _):
                installOfflineScript()
                onPageReady?()
            default: NSLog("Ignored page message: action=%@", action)
            }
        }

        /// Offers "open in KOReader" for the formats it is given, and reports when a book covers the page.
        private static let koreaderScript = """
            window.LibraryNative = { koreaderFormats: () => '\(KoreaderFormat.allCases.map(\.rawValue).joined(separator: ","))' };
            (() => {
              const overlay = document.getElementById('immersive-reader-overlay');
              if (!overlay) return;
              let isOpen = false;
              new MutationObserver(() => {
                if (overlay.classList.contains('open') === isOpen) return;
                isOpen = !isOpen;
                window.webkit.messageHandlers.library.postMessage({ action: isOpen ? 'readerOpen' : 'readerClose' });
              }).observe(overlay, { attributes: true, attributeFilter: ['class'] });
            })();
            """

        /// `window.libraryAppOffline` (a Set of downloaded book ids) tells the page it runs in the app and which
        /// books have an offline copy; `window.libraryAppIsOffline` whether the server is unreachable. Both are set
        /// before the page's scripts run and refreshed on every change, when the page's
        /// `libraryAppSetOffline` is also called.
        func installOfflineScript() {
            let ids = store.downloadedBookIDs().map(String.init).joined(separator: ",")
            let isOffline = connection.schemeHandler.isOffline
            let source = "window.libraryAppOffline = new Set([\(ids)]); window.libraryAppIsOffline = \(isOffline);"
                + " if (window.libraryAppSetOffline) window.libraryAppSetOffline(\(isOffline));"
            guard let controller = webView?.configuration.userContentController else { return }
            controller.removeAllUserScripts()
            controller.addUserScript(WKUserScript(source: source, injectionTime: .atDocumentStart, forMainFrameOnly: true))
            if connection.koreaderOpener.isAvailable {
                controller.addUserScript(WKUserScript(source: Self.koreaderScript, injectionTime: .atDocumentEnd, forMainFrameOnly: true))
            }
            webView?.evaluateJavaScript(source) { _, error in
                if let error { NSLog("Offline list update failed: %@", error.localizedDescription) }
            }
        }
    }
}

import Foundation

// The C functions KOReader calls, see frontend/device/sdl/ioslibrary.lua there. All of them are called on the main
// thread, where KOReader runs. The caller frees the strings it gets.

@_cdecl("ko_ios_library_show")
public func koreaderShowLibrary() -> Bool {
    MainActor.assumeIsolated { EmbeddedLibrary.shared.show() }
}

@_cdecl("ko_ios_library_wait")
public func koreaderWaitForLibrary() -> UnsafeMutablePointer<CChar>? {
    MainActor.assumeIsolated { EmbeddedLibrary.shared.waitUntilClosed().flatMap { strdup($0.path) } }
}

@_cdecl("ko_ios_library_post")
public func koreaderPostToLibrary(_ path: UnsafePointer<CChar>, _ body: UnsafePointer<CChar>) -> Int32 {
    let (path, body) = (String(cString: path), String(cString: body))
    return MainActor.assumeIsolated { LibraryRequests.shared.post(path: path, body: body) }
}

@_cdecl("ko_ios_library_get")
public func koreaderGetFromLibrary(_ path: UnsafePointer<CChar>, _ allowRemote: Bool) -> Int32 {
    let path = String(cString: path)
    return MainActor.assumeIsolated { LibraryRequests.shared.get(path: path) }
}

@_cdecl("ko_ios_library_take_answer")
public func koreaderTakeLibraryAnswer(_ id: Int32) -> UnsafeMutablePointer<CChar>? {
    MainActor.assumeIsolated { LibraryRequests.shared.takeAnswer(id).flatMap { strdup($0) } }
}

@_cdecl("ko_ios_library_download_book")
public func koreaderDownloadLibraryBook(
    _ bookID: Int32,
    _ format: UnsafePointer<CChar>,
    _ title: UnsafePointer<CChar>,
    _ author: UnsafePointer<CChar>
) -> Int32 {
    let (format, title, author) = (String(cString: format), String(cString: title), String(cString: author))
    return MainActor.assumeIsolated {
        LibraryRequests.shared.downloadBook(bookID: Int(bookID), formatName: format, title: title, author: author)
    }
}

@_cdecl("ko_ios_library_poll_download")
public func koreaderPollLibraryDownload(_ id: Int32) -> UnsafeMutablePointer<CChar>? {
    MainActor.assumeIsolated { LibraryRequests.shared.pollDownload(id).flatMap { strdup($0) } }
}

@_cdecl("ko_ios_library_cancel_download")
public func koreaderCancelLibraryDownload(_ id: Int32) {
    MainActor.assumeIsolated { LibraryRequests.shared.cancelDownload(id) }
}

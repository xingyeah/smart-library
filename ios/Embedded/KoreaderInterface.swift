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

@_cdecl("ko_ios_library_take_answer")
public func koreaderTakeLibraryAnswer(_ id: Int32) -> UnsafeMutablePointer<CChar>? {
    MainActor.assumeIsolated { LibraryRequests.shared.takeAnswer(id).flatMap { strdup($0) } }
}

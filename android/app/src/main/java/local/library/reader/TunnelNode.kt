package local.library.reader

/** What a [TunnelNode] is doing. */
sealed interface NodeState {
    object Starting : NodeState
    object Running : NodeState
    class NeedsLogin(val url: String) : NodeState
    class Failed(val reason: String) : NodeState
}

/** A running Tailscale node; [TailscaleNode] is the real one. All calls may block. */
interface TunnelNode {
    val gateway: TailnetGateway

    fun state(): NodeState

    /** The login address as a PNG to scan with a phone. */
    fun loginQrPng(): ByteArray

    fun onNetworkChange()

    fun close()
}

/** What [RemoteAccess] remembers between starts of the app. */
interface RemoteAccessMemory {
    var isEnabled: Boolean
    /** False until the first login, and again once Tailscale no longer accepts this device. */
    var isLoggedIn: Boolean
}

package local.library.reader

import java.net.HttpURLConnection
import java.net.URI
import java.net.URL

private const val ACCESS_KEY_HEADER = "X-Tunnel-Key"
private const val TARGET_HEADER = "X-Tunnel-Target"
private const val TAILNET_FIRST_OCTET = 100
/** Tailscale hands out 100.64.0.0/10. */
private val TAILNET_SECOND_OCTETS = 64..127

/** The loopback port of the app's own Tailscale node; [accessKey] keeps other apps on the device out. */
class TailnetGateway(val port: Int, val accessKey: String)

/** The way to a tailnet address for a device without the Tailscale app; see [RemoteAccess]. */
interface TailnetRoute {
    /** Null unless the node is connected; requests then go out directly, for example through the Tailscale app. */
    val gateway: TailnetGateway?

    /** Starts the node if the user allows it and waits until it is connected; null when it is not. */
    suspend fun connect(): TailnetGateway?

    /** Called when the server answers without the node, which then only costs battery. */
    suspend fun disconnect()
}

fun isTailnetAddress(baseUrl: String): Boolean {
    val octets = URI(baseUrl).host.orEmpty().split('.').map { it.toIntOrNull() ?: return false }
    return octets.size == 4 && octets[0] == TAILNET_FIRST_OCTET && octets[1] in TAILNET_SECOND_OCTETS
}

/** Opens [pathAndQuery] at [baseUrl], through [gateway] when there is one and the address needs it. */
fun openLibraryConnection(baseUrl: String, pathAndQuery: String, gateway: TailnetGateway?): HttpURLConnection {
    if (gateway == null || !isTailnetAddress(baseUrl)) {
        return URL(baseUrl + pathAndQuery).openConnection() as HttpURLConnection
    }
    val connection = URL("http://127.0.0.1:${gateway.port}$pathAndQuery").openConnection() as HttpURLConnection
    connection.setRequestProperty(ACCESS_KEY_HEADER, gateway.accessKey)
    connection.setRequestProperty(TARGET_HEADER, URI(baseUrl).authority)
    return connection
}

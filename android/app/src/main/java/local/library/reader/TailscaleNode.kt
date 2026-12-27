package local.library.reader

import android.content.Context
import android.net.ConnectivityManager
import android.util.Log
import java.io.File
import java.net.NetworkInterface
import java.net.SocketException
import local.library.tunnel.InterfaceSource
import local.library.tunnel.Node
import local.library.tunnel.Tunnel
import org.json.JSONArray
import org.json.JSONObject

private const val LOG_TAG = "TailscaleNode"
private const val STATE_FOLDER = "tailscale"
private const val HOST_NAME = "library-ereader"
private const val QR_SIZE_PX = 480L
private const val STATE_RUNNING = "Running"
private const val STATE_NEEDS_LOGIN = "NeedsLogin"

/** The node from `android/tunnel`. Its identity stays in the app's private folder and leaves with the app. */
class TailscaleNode private constructor(
    private val node: Node,
    private val connectivityManager: ConnectivityManager,
) : TunnelNode {
    override val gateway = TailnetGateway(node.port().toInt(), node.accessKey())

    override fun state(): NodeState {
        val answer = JSONObject(node.statusJSON())
        val error = answer.optString("error")
        val loginUrl = answer.optString("loginUrl")
        val state = answer.optString("state")
        return when {
            error.isNotEmpty() -> NodeState.Failed(error)
            state == STATE_RUNNING -> NodeState.Running
            state == STATE_NEEDS_LOGIN && loginUrl.isNotEmpty() -> NodeState.NeedsLogin(loginUrl)
            else -> NodeState.Starting
        }
    }

    override fun loginQrPng(): ByteArray = node.loginQR(QR_SIZE_PX)

    override fun onNetworkChange() {
        val network = connectivityManager.activeNetwork
        node.networkChanged(connectivityManager.getLinkProperties(network)?.interfaceName.orEmpty())
    }

    override fun close() = node.close()

    companion object {
        /** Throws when the node cannot start, and [LinkageError] on a processor other than arm64. */
        fun open(context: Context, connectivityManager: ConnectivityManager): TunnelNode {
            val node = Tunnel.open(File(context.filesDir, STATE_FOLDER).path, HOST_NAME, AndroidInterfaces)
            return TailscaleNode(node, connectivityManager).also { it.onNetworkChange() }
        }
    }
}

/** Android 11 refuses Go's own way of listing the network interfaces, while Java's still works. */
private object AndroidInterfaces : InterfaceSource {
    override fun interfacesJSON(): String {
        val listed = JSONArray()
        for (item in NetworkInterface.getNetworkInterfaces()) {
            try {
                listed.put(describe(item))
            } catch (error: SocketException) {
                Log.w(LOG_TAG, "Interface went away while it was read: name=${item.name}", error)
            }
        }
        return listed.toString()
    }

    private fun describe(item: NetworkInterface): JSONObject {
        val addresses = item.interfaceAddresses.map { entry ->
            // An IPv6 link-local address carries a %zone, which has no place in CIDR notation
            "${entry.address.hostAddress.orEmpty().substringBefore('%')}/${entry.networkPrefixLength}"
        }
        return JSONObject()
            .put("name", item.name)
            .put("index", item.index)
            .put("mtu", item.mtu)
            .put("isUp", item.isUp)
            .put("isLoopback", item.isLoopback)
            .put("isPointToPoint", item.isPointToPoint)
            .put("hasMulticast", item.supportsMulticast())
            .put("addresses", JSONArray(addresses))
    }
}

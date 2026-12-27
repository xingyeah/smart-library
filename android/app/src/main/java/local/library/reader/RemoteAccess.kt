package local.library.reader

import android.os.SystemClock
import android.util.Log
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull

private const val LOG_TAG = "RemoteAccess"
private const val CONNECT_TIMEOUT_MS = 15_000L
private const val STARTING_POLL_MS = 250L
private const val LOGIN_POLL_MS = 1_000L
/** Only to notice that Tailscale stopped accepting the device; every look wakes an e-reader's processor. */
private const val SETTLED_POLL_MS = 15_000L

sealed interface RemoteAccessStatus {
    object Off : RemoteAccessStatus
    object Connecting : RemoteAccessStatus
    object Connected : RemoteAccessStatus
    class NeedsLogin(val url: String, val qrPng: ByteArray) : RemoteAccessStatus
    class Failed(val reason: String) : RemoteAccessStatus
}

/** What the device can do right now, asked each time a node is about to start. */
class TunnelDevice(val hasNetwork: () -> Boolean, val openNode: () -> TunnelNode)

/**
 * A Tailscale node inside the app, for e-readers that close the Tailscale app as soon as the library is opened.
 * It runs only while the app is in front and the server does not answer on the LAN; [ServerClient.probe] decides
 * that. The exception is the first login, which also works at home. See docs/adr/0007.
 */
class RemoteAccess(
    private val memory: RemoteAccessMemory,
    private val device: TunnelDevice,
    private val scope: CoroutineScope,
) : TailnetRoute {
    private val enabledState = MutableStateFlow(memory.isEnabled)
    private val statusState = MutableStateFlow<RemoteAccessStatus>(RemoteAccessStatus.Off)
    private val nodeLock = Mutex()
    private var node: TunnelNode? = null
    private var watchJob: Job? = null
    @Volatile private var isInForeground = false

    @Volatile override var gateway: TailnetGateway? = null
        private set

    val isEnabled: StateFlow<Boolean> = enabledState
    val status: StateFlow<RemoteAccessStatus> = statusState

    fun setEnabled(isEnabled: Boolean) {
        memory.isEnabled = isEnabled
        enabledState.value = isEnabled
        scope.launch { if (isEnabled) openNode() else closeNode() }
    }

    fun onForeground() {
        isInForeground = true
        if (isEnabled.value && !memory.isLoggedIn) scope.launch { openNode() }
    }

    fun onBackground() {
        isInForeground = false
        scope.launch { closeNode() }
    }

    fun onNetworkChange() {
        scope.launch(Dispatchers.IO) { nodeLock.withLock { node?.onNetworkChange() } }
    }

    override suspend fun connect(): TailnetGateway? {
        if (!openNode()) return null
        withTimeoutOrNull(CONNECT_TIMEOUT_MS) { statusState.first { it !is RemoteAccessStatus.Connecting } }
        return gateway
    }

    override suspend fun disconnect() {
        if (memory.isLoggedIn) closeNode()
    }

    /** False when the node may not run now or cannot start. */
    private suspend fun openNode(): Boolean = withContext(Dispatchers.IO) {
        nodeLock.withLock {
            if (node != null) return@withLock true
            if (!isEnabled.value || !isInForeground || !device.hasNetwork()) return@withLock false
            statusState.value = RemoteAccessStatus.Connecting
            try {
                val opened = device.openNode()
                node = opened
                watchJob = scope.launch(Dispatchers.IO) { watch(opened) }
                true
            } catch (error: Exception) {
                fail(error)
            } catch (error: LinkageError) {
                fail(error)
            }
        }
    }

    private fun fail(error: Throwable): Boolean {
        Log.w(LOG_TAG, "Node did not start", error)
        statusState.value = RemoteAccessStatus.Failed(error.message ?: error.javaClass.simpleName)
        return false
    }

    private suspend fun closeNode() = withContext(Dispatchers.IO) {
        nodeLock.withLock {
            watchJob?.cancel()
            watchJob = null
            gateway = null
            node?.close()
            node = null
            statusState.value = RemoteAccessStatus.Off
        }
    }

    private suspend fun watch(node: TunnelNode) {
        val startedAt = SystemClock.elapsedRealtime()
        while (true) {
            val state = node.state()
            nodeLock.withLock {
                if (this.node !== node) return
                if (state is NodeState.Running && gateway == null) {
                    Log.i(LOG_TAG, "Tunnel connected after ${SystemClock.elapsedRealtime() - startedAt} ms")
                }
                show(state, node)
            }
            delay(pollDelayMs(state))
        }
    }

    private fun show(state: NodeState, node: TunnelNode) {
        if (state is NodeState.Running) memory.isLoggedIn = true
        if (state is NodeState.NeedsLogin) memory.isLoggedIn = false
        gateway = if (state is NodeState.Running) node.gateway else null
        statusState.value = when (state) {
            is NodeState.Starting -> RemoteAccessStatus.Connecting
            is NodeState.Running -> RemoteAccessStatus.Connected
            is NodeState.NeedsLogin -> loginStatus(state.url, node)
            is NodeState.Failed -> RemoteAccessStatus.Failed(state.reason)
        }
    }

    private fun loginStatus(url: String, node: TunnelNode): RemoteAccessStatus {
        val shown = statusState.value
        if (shown is RemoteAccessStatus.NeedsLogin && shown.url == url) return shown
        return RemoteAccessStatus.NeedsLogin(url, node.loginQrPng())
    }

    private fun pollDelayMs(state: NodeState): Long = when (state) {
        is NodeState.Starting, is NodeState.Failed -> STARTING_POLL_MS
        is NodeState.NeedsLogin -> LOGIN_POLL_MS
        is NodeState.Running -> SETTLED_POLL_MS
    }
}

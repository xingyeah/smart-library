package local.library.reader

import android.app.Application
import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.util.Log
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import java.io.File
import java.io.IOException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

private const val LOG_TAG = "AppModel"
private const val STATUS_FORBIDDEN = 403
private const val OFFLINE_FOLDER = "Offline"

/** Why a connect attempt failed, already worded for the connect page. */
class ConnectFailure(val message: String)

class AppModel(application: Application) : AndroidViewModel(application) {
    private val configStore = ServerConfigStore(application)
    private val display = DisplaySettings(application)
    val store = OfflineStore(File(application.filesDir, OFFLINE_FOLDER))
    private val connectionState = MutableStateFlow<Connection?>(null)
    private val replacedConfigState = MutableStateFlow<ServerConfig?>(null)
    private val settingsState = MutableStateFlow(false)
    private val pageTurnEvents = MutableSharedFlow<Int>(extraBufferCapacity = 1)

    val connection: StateFlow<Connection?> = connectionState

    /**
     * The server being replaced while the connect page shows; its saved config stays until a new one connects,
     * so cancelling (or quitting the app) keeps it.
     */
    val replacedConfig: StateFlow<ServerConfig?> = replacedConfigState
    val isShowingSettings: StateFlow<Boolean> = settingsState
    val isEinkMode: StateFlow<Boolean> = display.isEinkMode

    /** Screens to turn in the open book, asked for with a key: 1 forward, -1 back. */
    val pageTurns: SharedFlow<Int> = pageTurnEvents
    private val readerOpenState = MutableStateFlow(false)
    val isReaderOpen: StateFlow<Boolean> = readerOpenState

    private val connectivityManager =
        application.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
    val remoteAccess = RemoteAccess(
        memory = RemoteAccessSettings(application),
        device = TunnelDevice(
            hasNetwork = { connectivityManager.activeNetwork != null },
            openNode = { TailscaleNode.open(application, connectivityManager) },
        ),
        scope = viewModelScope,
    )
    // Wi-Fi to cellular changes which address works, so the server is probed again on every network change
    private val networkCallback = object : ConnectivityManager.NetworkCallback() {
        // Also called right after registering, with the network that is already in use
        private var currentNetwork = connectivityManager.activeNetwork

        override fun onAvailable(network: Network) = switchTo(network)
        override fun onLost(network: Network) = switchTo(null)

        private fun switchTo(network: Network?) {
            if (network != currentNetwork) connectionState.value?.client?.onNetworkChange()
            currentNetwork = network
            onNetworkChange()
        }
    }

    init {
        store.discardIncompleteBooks()
        configStore.load()?.let(::connect)
        connectivityManager.registerDefaultNetworkCallback(networkCallback)
        // A login finishes long after the probe that asked for the tunnel has given up
        viewModelScope.launch {
            remoteAccess.status.collect { if (it is RemoteAccessStatus.Connected) refreshConnection() }
        }
    }

    private fun onNetworkChange() {
        remoteAccess.onNetworkChange()
        refreshConnection()
    }

    override fun onCleared() {
        connectivityManager.unregisterNetworkCallback(networkCallback)
        connectionState.value?.close()
    }

    fun connect(config: ServerConfig) {
        // Queued progress is keyed by book id, and the same id is another book on another server
        val previous = replacedConfigState.value ?: connectionState.value?.config
        if (previous != null && !previous.isSameServer(config)) store.clearAllPendingProgress()
        configStore.save(config)
        replacedConfigState.value = null
        connectionState.value?.close()
        connectionState.value = Connection(config, configStore, store, remoteAccess).also { connection ->
            connection.downloader.pdfPageQuery = { if (isEinkMode.value) EINK_PDF_PAGE_QUERY else "" }
        }
    }

    /** Re-picks the server address; called on network changes and when the app comes back to the foreground. */
    fun refreshConnection() {
        val current = connectionState.value ?: return
        viewModelScope.launch(Dispatchers.IO) {
            current.proxy.checkServer()
            if (!current.proxy.isOffline.value) current.koreaderBookInfoSync.saveMissing()
        }
    }

    /** Connects to the [address] the user picked from the list; the usual order applies again on another network. */
    suspend fun switchTo(address: String): PingAnswer {
        val client = connectionState.value?.client ?: return PingAnswer.UNREACHABLE
        // Also after a failure: the address in use may be the one that has just not answered
        return client.switchTo(address).also { refreshConnection() }
    }

    /** Checks the pasted address against `/api/stats` and connects to it; returns why it failed, or null. */
    suspend fun connectTo(address: String): ConnectFailure? {
        val app = getApplication<Application>()
        val parsed = try {
            ServerConfig.parse(address)
        } catch (error: InvalidServerAddressException) {
            return ConnectFailure(error.message.orEmpty())
        }
        val config = parsed.withFallbackToken(replacedConfigState.value?.token.orEmpty())
        val isUsingSavedToken = parsed.token.isEmpty() && config.token.isNotEmpty()
        val client = ServerClient(config)
        val response = try {
            withContext(Dispatchers.IO) { client.get("/api/stats") }
        } catch (error: IOException) {
            Log.w(LOG_TAG, "Connect check failed: address=${config.baseUrl}", error)
            return ConnectFailure(app.getString(R.string.connect_error_unreachable, error.message.orEmpty()))
        }
        if (response.status != 200) {
            return ConnectFailure(
                if (response.status == STATUS_FORBIDDEN) {
                    app.getString(if (isUsingSavedToken) R.string.connect_error_saved_token else R.string.connect_error_token)
                } else app.getString(R.string.connect_error_status, response.status),
            )
        }
        // The other address is fetched this once; after that the list changes only through the settings page
        val reported = withContext(Dispatchers.IO) { client.fetchReportedAddresses() }.orEmpty()
        connect(ServerConfig.of(config.baseUrl, config.token, reported).adding(listOf(config.baseUrl)))
        return null
    }

    /** Shows the connect page for another server; downloaded books stay. */
    fun startServerChange() {
        replacedConfigState.value = connectionState.value?.config
        connectionState.value?.close()
        connectionState.value = null
        settingsState.value = false
    }

    fun cancelServerChange() {
        replacedConfigState.value?.let(::connect)
    }

    fun showSettings(isShown: Boolean) {
        settingsState.value = isShown
    }

    /** True on a device that has nothing but an e-ink screen, where the settings do not offer the switch. */
    var isEinkModeFixed = false
        private set

    fun setEinkMode(isEinkMode: Boolean) = display.setEinkMode(isEinkMode)

    fun fixEinkMode() {
        isEinkModeFixed = true
        setEinkMode(true)
    }

    fun onReaderOpenChange(isOpen: Boolean) {
        readerOpenState.value = isOpen
    }

    /** Whether the volume and page keys belong to the book right now; anywhere else they keep their normal job. */
    fun canTurnPages(): Boolean = isEinkMode.value && isReaderOpen.value && !settingsState.value

    fun turnPage(step: Int) {
        pageTurnEvents.tryEmit(step)
    }
}

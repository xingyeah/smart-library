package local.library.reader

import android.util.Log
import java.io.IOException
import java.net.HttpURLConnection
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.cancel
import kotlinx.coroutines.cancelChildren
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.selects.select
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONException
import org.json.JSONObject

private const val LOG_TAG = "ServerClient"
/** Long enough for a slow PDF page render over Tailscale on cellular; a probe decides reachability instead. */
private const val REQUEST_TIMEOUT_MS = 30_000
private const val PROBE_TIMEOUT_MS = 4_000
/** Each later address starts this much after the one before, so a LAN address that answers wins over Tailscale. */
private const val PROBE_STAGGER_MS = 300L
/** At home the server answers well within this, so there the tunnel does not start. */
private const val TUNNEL_HEAD_START_MS = 1_500L
/** A new tunnel, or one that has just changed networks, loses the first requests while it looks for its way. */
private const val TUNNEL_PING_ATTEMPTS = 3
/** Answers without a token, so the token is never sent to an address not (yet) known to be this server. */
private const val PING_PATH = "/api/ping"
private const val PING_APP_NAME = "smart-library"
private const val CONNECTION_PATH = "/api/connection"
private const val VERIFY_PATH = "/api/stats"
private const val TOKEN_COOKIE_NAME = "lib_token"
private val PASSED_HEADERS = listOf("Range", "Content-Type", "Accept", "If-None-Match")
private val RETURNED_HEADERS =
    listOf("Content-Type", "Content-Range", "Accept-Ranges", "Content-Disposition", "ETag", "Cache-Control")

/** What came back when an address was asked whether it is the library. */
enum class PingAnswer {
    LIBRARY,
    /** Something accepts connections there, or the tunnel leads there, but no library answers in time. */
    SILENT,
    UNREACHABLE,
}

/** What [ServerClient.addVerifiedAddress] did with a typed address. */
sealed interface AddAddressOutcome {
    object Added : AddAddressOutcome
    object AlreadyKnown : AddAddressOutcome
    object TokenRejected : AddAddressOutcome
    object Unreachable : AddAddressOutcome
    class UnexpectedStatus(val status: Int) : AddAddressOutcome
}

/**
 * Talks to the library server. The LAN token goes in the `lib_token` cookie the gate expects, so the web page
 * never sees it. Requests go to [activeBaseUrl]; [probe] picks it from the configured addresses.
 * [send] blocks, so call it from a background thread.
 */
class ServerClient(initialConfig: ServerConfig, private val tailnetRoute: TailnetRoute? = null) {
    @Volatile var config: ServerConfig = initialConfig
        private set
    private val activeAddressState = MutableStateFlow(initialConfig.addresses.first())
    val activeAddress: StateFlow<String> = activeAddressState
    val activeBaseUrl: String get() = activeAddressState.value

    /** Called when the address list changes (sync or delete), so it can be saved. */
    var onAddressesChange: ((ServerConfig) -> Unit)? = null

    private val probeScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var runningProbe: Deferred<Boolean>? = null
    /** Held while an address is being chosen, so that a probe does not stop the tunnel [switchTo] is using. */
    private val choiceLock = Mutex()
    private val networkGeneration = AtomicInteger()
    /** Chosen by the user; wins over the usual order until the network changes or it stops answering. */
    @Volatile private var pickedAddress: String? = null

    /** Throws [IOException] when the server cannot be reached; HTTP error statuses are returned, not thrown. */
    @Throws(IOException::class)
    fun send(request: ProxyRequest): ProxyResponse =
        send(request, activeBaseUrl, config.token, REQUEST_TIMEOUT_MS)

    @Throws(IOException::class)
    fun get(pathAndQuery: String): ProxyResponse = send(ProxyRequest("GET", pathAndQuery))

    /**
     * Streams a GET response directly into [destFile], validating `Content-Length` when provided.
     * Throws [IOException] on HTTP != 200, size mismatch, or cancellation.
     */
    @Throws(IOException::class)
    fun downloadToFile(
        pathAndQuery: String,
        destFile: java.io.File,
        onProgress: (doneBytes: Long, totalBytes: Long) -> Unit,
    ) {
        val connection = openLibraryConnection(activeBaseUrl, pathAndQuery, tailnetRoute?.gateway)
        try {
            connection.requestMethod = "GET"
            connection.connectTimeout = REQUEST_TIMEOUT_MS
            connection.readTimeout = REQUEST_TIMEOUT_MS
            if (config.token.isNotEmpty()) connection.setRequestProperty("Cookie", "$TOKEN_COOKIE_NAME=${config.token}")
            val status = connection.responseCode
            if (status != HttpURLConnection.HTTP_OK) throw DownloadException("服务器返回 $status")
            val totalBytes = connection.contentLengthLong
            val buffer = ByteArray(16 * 1024)
            var written = 0L
            connection.inputStream.use { input ->
                destFile.outputStream().use { output ->
                    while (true) {
                        if (Thread.currentThread().isInterrupted) throw IOException("下载已取消")
                        val read = input.read(buffer)
                        if (read < 0) break
                        output.write(buffer, 0, read)
                        written += read
                        onProgress(written, totalBytes)
                    }
                    output.flush()
                }
            }
            if (totalBytes > 0 && written != totalBytes) {
                throw DownloadException("文件大小不完整（$written / $totalBytes 字节）")
            }
        } finally {
            connection.disconnect()
        }
    }

    /**
     * Tries every address (staggered, first answer wins) and switches to the one that answered. Returns false
     * when none did. Calls made while a probe runs wait for that probe.
     */
    suspend fun probe(): Boolean {
        val shared = synchronized(this) {
            runningProbe ?: probeScope.async { runProbe() }.also { runningProbe = it }
        }
        try {
            return shared.await()
        } finally {
            synchronized(this) { if (runningProbe === shared && shared.isCompleted) runningProbe = null }
        }
    }

    /** Tries only direct (non-Tailnet) addresses without starting the tunnel. */
    suspend fun probeDirect(): Boolean = choiceLock.withLock {
        val directAddresses = config.addresses.filterNot(::isTailnetAddress)
        if (directAddresses.isEmpty()) return@withLock false
        val base = withTimeoutOrNull(PROBE_TIMEOUT_MS.toLong()) { firstAnswering(directAddresses) } ?: return@withLock false
        use(base)
        true
    }

    /** Addresses that did not answer on the former network may do so now; a probe that is under way starts over. */
    fun onNetworkChange() {
        pickedAddress = null
        networkGeneration.incrementAndGet()
    }

    /** Switches to [address] if the library answers there, and stays there until the network changes. */
    suspend fun switchTo(address: String): PingAnswer = choiceLock.withLock {
        val answer = pingOverItsRoute(address)
        if (answer == PingAnswer.LIBRARY) {
            pickedAddress = address
            use(address)
        }
        answer
    }

    private suspend fun runProbe(): Boolean = choiceLock.withLock {
        var base: String?
        do {
            val generation = networkGeneration.get()
            base = findPickedAddress() ?: findAnsweringAddress()
        } while (generation != networkGeneration.get())
        base?.let { use(it) }
        base != null
    }

    private suspend fun use(base: String) {
        activeAddressState.value = base
        if (!isTailnetAddress(base)) tailnetRoute?.disconnect()
    }

    private suspend fun findPickedAddress(): String? {
        val picked = pickedAddress ?: return null
        if (pingOverItsRoute(picked) == PingAnswer.LIBRARY) return picked
        pickedAddress = null
        return null
    }

    private suspend fun pingOverItsRoute(address: String): PingAnswer = withContext(Dispatchers.IO) {
        if (!isTailnetAddress(address)) return@withContext ping(address)
        tailnetRoute?.connect()
        var answer = PingAnswer.UNREACHABLE
        repeat(TUNNEL_PING_ATTEMPTS) {
            if (answer != PingAnswer.LIBRARY) answer = ping(address)
        }
        answer
    }

    /**
     * An address that answers directly wins. Seen from another network the home address often stays silent until the
     * probe times out, so the tunnel starts after [TUNNEL_HEAD_START_MS] without waiting for that.
     */
    private suspend fun findAnsweringAddress(): String? = coroutineScope {
        val direct = async { firstAnswering(config.addresses) }
        withTimeoutOrNull(TUNNEL_HEAD_START_MS) { direct.await() }?.let { return@coroutineScope it }
        val tunnel = async { firstAnsweringThroughTunnel() }
        val base = select {
            direct.onAwait { it ?: tunnel.await() }
            tunnel.onAwait { it ?: direct.await() }
        }
        coroutineContext.cancelChildren()
        base
    }

    private suspend fun firstAnsweringThroughTunnel(): String? {
        val tailnetAddresses = config.addresses.filter(::isTailnetAddress)
        if (tailnetAddresses.isEmpty() || tailnetRoute?.connect() == null) return null
        repeat(TUNNEL_PING_ATTEMPTS) { firstAnswering(tailnetAddresses)?.let { return it } }
        return null
    }

    private suspend fun firstAnswering(addresses: List<String>): String? {
        val winner = CompletableDeferred<String?>()
        val remaining = AtomicInteger(addresses.size)
        // Blocking sockets cannot be cancelled, so the attempts run outside this scope and are left to time out
        val attempts = addresses.mapIndexed { index, base ->
            probeScope.launch {
                if (index > 0) delay(index * PROBE_STAGGER_MS)
                if (ping(base) == PingAnswer.LIBRARY) winner.complete(base)
                else if (remaining.decrementAndGet() == 0) winner.complete(null)
            }
        }
        val base = winner.await()
        attempts.forEach { it.cancel() }
        return base
    }

    private fun ping(base: String): PingAnswer {
        val connection = openLibraryConnection(base, PING_PATH, tailnetRoute?.gateway)
        connection.connectTimeout = PROBE_TIMEOUT_MS
        connection.readTimeout = PROBE_TIMEOUT_MS
        try {
            connection.connect()
        } catch (error: IOException) {
            Log.d(LOG_TAG, "Probe failed: address=$base error=${error.message}")
            return PingAnswer.UNREACHABLE
        }
        return try {
            val response = readResponse(connection)
            // Anything else answering on this address (a router page, another device) is not the library
            if (response.status == 200 && isLibraryPing(response.body)) PingAnswer.LIBRARY else PingAnswer.SILENT
        } catch (error: IOException) {
            Log.d(LOG_TAG, "Probe got no answer: address=$base error=${error.message}")
            connection.disconnect()
            PingAnswer.SILENT
        }
    }

    private fun isLibraryPing(body: ByteArray): Boolean = try {
        JSONObject(String(body)).optString("app") == PING_APP_NAME
    } catch (error: JSONException) {
        false
    }

    /**
     * The addresses the server reports at `/api/connection`; null when it cannot be reached or does not report
     * any (an older server answers 404).
     */
    fun fetchReportedAddresses(): List<String>? {
        val response = try {
            get(CONNECTION_PATH)
        } catch (error: IOException) {
            Log.w(LOG_TAG, "Could not fetch reported addresses: address=$activeBaseUrl", error)
            return null
        }
        if (response.status != 200) return null
        val reported = try {
            JSONObject(String(response.body)).optJSONArray("addresses")
        } catch (error: JSONException) {
            Log.w(LOG_TAG, "Reported addresses are not JSON: address=$activeBaseUrl", error)
            null
        } ?: return null
        return (0 until reported.length()).map { reported.getString(it) }
    }

    fun close() {
        probeScope.cancel()
    }

    /** Adds the addresses not known yet and returns how many were added. */
    fun addAddresses(urls: List<String>): Int {
        val updated = config.adding(urls)
        val added = updated.addresses.size - config.addresses.size
        if (added > 0) apply(updated)
        return added
    }

    /**
     * Adds [url] once the server there accepts the saved token, so a typo or another device's address never enters
     * the list. Blocks, so call it from a background thread.
     */
    fun addVerifiedAddress(url: String): AddAddressOutcome {
        val address = ServerConfig.normalizeAddress(url)
        if (address in config.addresses) return AddAddressOutcome.AlreadyKnown
        val response = try {
            send(ProxyRequest("GET", VERIFY_PATH), address, config.token, PROBE_TIMEOUT_MS)
        } catch (error: IOException) {
            Log.w(LOG_TAG, "Typed address unreachable: address=$address", error)
            return AddAddressOutcome.Unreachable
        }
        return when (response.status) {
            200 -> AddAddressOutcome.Added.also { addAddresses(listOf(address)) }
            403 -> AddAddressOutcome.TokenRejected
            else -> AddAddressOutcome.UnexpectedStatus(response.status)
        }
    }

    fun removeAddress(url: String) {
        apply(config.removing(url))
        if (pickedAddress == url) pickedAddress = null
        if (activeBaseUrl !in config.addresses) activeAddressState.value = config.addresses.first()
    }

    private fun apply(updated: ServerConfig) {
        if (updated == config) return
        config = updated
        onAddressesChange?.invoke(updated)
    }

    @Throws(IOException::class)
    private fun send(request: ProxyRequest, base: String, token: String, timeoutMs: Int): ProxyResponse {
        val connection = openLibraryConnection(base, request.pathAndQuery, tailnetRoute?.gateway)
        try {
            connection.requestMethod = request.method
            connection.connectTimeout = timeoutMs
            connection.readTimeout = timeoutMs
            for (name in PASSED_HEADERS) request.headers[name]?.let { connection.setRequestProperty(name, it) }
            if (token.isNotEmpty()) connection.setRequestProperty("Cookie", "$TOKEN_COOKIE_NAME=$token")
            request.body?.let { body ->
                connection.doOutput = true
                connection.outputStream.use { it.write(body) }
            }
            return readResponse(connection)
        } catch (error: IOException) {
            connection.disconnect()
            throw error
        }
    }

    private fun readResponse(connection: HttpURLConnection): ProxyResponse {
        val status = connection.responseCode
        val stream = if (status >= HttpURLConnection.HTTP_BAD_REQUEST) connection.errorStream else connection.inputStream
        val body = stream?.use { it.readBytes() } ?: ByteArray(0)
        val headers = RETURNED_HEADERS.mapNotNull { name ->
            connection.getHeaderField(name)?.let { name to it }
        }.toMap()
        return ProxyResponse(status, headers, body)
    }
}

package local.library.reader

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.os.SystemClock
import android.util.Log
import java.io.IOException
import java.net.SocketTimeoutException
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.joinAll
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONObject

private const val LOG_TAG = "LibraryRequests"
/** The tunnel costs battery, so it stops this long after the last request. */
private const val IDLE_MS = 180_000L
/** The same after a request that others seldom follow, like the reading progress when a book is closed. */
private const val SHORT_IDLE_MS = 10_000L
private const val SYNC_PATH = "/api/reading/sync"
/** `route=direct` in the query: the request is not worth starting the tunnel, or keeping it. */
private const val ROUTE_PARAMETER = "route"
private const val DIRECT_ROUTE = "direct"
/** Answers nobody came for, because the book was closed meanwhile, are dropped beyond this number. */
private const val MAX_WAITING_ANSWERS = 16

/** Why a request has no answer from the server; the names are part of the interface to KOReader. */
enum class RequestFailure { NOT_CONNECTED, UNREACHABLE, TIMEOUT }

/**
 * Sends requests to the library server for a screen other than the library page, such as a book open in KOReader.
 * It uses the server that was connected on the library page. [post] returns at once; the caller asks for the answer
 * with [takeAnswer], as KOReader's code cannot be called from another thread.
 */
class LibraryRequests private constructor(context: Context) {
    private val configStore = ServerConfigStore(context)
    private val remoteAccess = RemoteAccess.shared(context)
    private val connectivityManager = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val lastId = AtomicInteger()
    private val answers = LinkedHashMap<Int, String>()
    private val routeLock = Mutex()
    private var client: ServerClient? = null
    private var clientConfig: ServerConfig? = null
    @Volatile private var checkedNetwork: Network? = null
    private var idleJob: Job? = null
    private var idleAt = 0L
    private val runningJobs: MutableSet<Job> = ConcurrentHashMap.newKeySet()

    /** Sends [body] as JSON and returns the number under which the answer can be taken. */
    fun post(path: String, body: String): Int {
        val id = lastId.incrementAndGet()
        val request = ProxyRequest("POST", path, body.toByteArray(), mapOf("Content-Type" to "application/json"))
        val isDirectOnly = request.query(ROUTE_PARAMETER) == DIRECT_ROUTE
        val idleMs = if (request.path == SYNC_PATH) SHORT_IDLE_MS else IDLE_MS
        if (!isDirectOnly) {
            remoteAccess.start(this)
            restartIdleTimer(idleMs)
        }
        val job = scope.launch {
            keep(id, if (isDirectOnly) sendDirectly(request) else send(request))
            if (!isDirectOnly) restartIdleTimer(idleMs)
        }
        runningJobs += job
        job.invokeOnCompletion { runningJobs -= job }
        return id
    }

    /** `{"status", "body"}` or `{"failure"}` as JSON, once; null while the answer is not there. */
    fun takeAnswer(id: Int): String? = synchronized(answers) { answers.remove(id) }

    /** For when KOReader leaves the screen: the tunnel waits for what is under way, but not for the idle time. */
    fun release() {
        scope.launch {
            runningJobs.toList().joinAll()
            synchronized(this@LibraryRequests) {
                idleJob?.cancel()
                idleAt = 0
            }
            remoteAccess.stop(this@LibraryRequests)
        }
    }

    private fun keep(id: Int, answer: String) = synchronized(answers) {
        answers[id] = answer
        if (answers.size > MAX_WAITING_ANSWERS) answers.remove(answers.keys.first())
    }

    /** Never shortens the time that an earlier request has asked for. */
    private fun restartIdleTimer(idleMs: Long) = synchronized(this) {
        idleAt = maxOf(idleAt, SystemClock.elapsedRealtime() + idleMs)
        idleJob?.cancel()
        idleJob = scope.launch {
            delay(idleAt - SystemClock.elapsedRealtime())
            remoteAccess.stop(this@LibraryRequests)
        }
    }

    /** Only where the server is known to answer without the tunnel. */
    private suspend fun sendDirectly(request: ProxyRequest): String {
        val client = routeLock.withLock { currentClient() ?: return failed(RequestFailure.NOT_CONNECTED) }
        val isDirect = connectivityManager.activeNetwork.let { it != null && it == checkedNetwork } &&
            !isTailnetAddress(client.activeBaseUrl)
        return if (isDirect) send(request) else failed(RequestFailure.UNREACHABLE)
    }

    private suspend fun send(request: ProxyRequest): String {
        val client = routeLock.withLock { currentClient() ?: return failed(RequestFailure.NOT_CONNECTED) }
        if (!routeLock.withLock { hasRoute(client) }) return failed(RequestFailure.UNREACHABLE)
        return try {
            answered(client.send(request))
        } catch (error: SocketTimeoutException) {
            Log.w(LOG_TAG, "No answer in time: path=${request.path}", error)
            checkedNetwork = null // the server may be gone
            failed(RequestFailure.TIMEOUT)
        } catch (error: IOException) {
            Log.w(LOG_TAG, "Request failed, looking for the server again: path=${request.path}", error)
            sendAgain(client, request)
        }
    }

    private suspend fun sendAgain(client: ServerClient, request: ProxyRequest): String {
        if (!client.probe()) return failed(RequestFailure.UNREACHABLE)
        return try {
            answered(client.send(request))
        } catch (error: IOException) {
            Log.w(LOG_TAG, "Request failed again: path=${request.path}", error)
            failed(RequestFailure.UNREACHABLE)
        }
    }

    /** Null before the user has connected to a server on the library page. */
    private fun currentClient(): ServerClient? {
        val config = configStore.load() ?: return null
        if (config != clientConfig) {
            client?.close()
            client = ServerClient(config, remoteAccess)
            clientConfig = config
            checkedNetwork = null
        }
        return client
    }

    /** Looks for the server when the network is another one than last time, or when the tunnel it needs has stopped. */
    private suspend fun hasRoute(client: ServerClient): Boolean {
        val network = connectivityManager.activeNetwork ?: return false
        if (network != checkedNetwork) {
            remoteAccess.onNetworkChange()
            client.onNetworkChange()
        } else if (!isTailnetAddress(client.activeBaseUrl) || remoteAccess.gateway != null) {
            return true
        }
        val isFound = client.probe()
        checkedNetwork = if (isFound) network else null
        return isFound
    }

    private fun answered(response: ProxyResponse): String =
        JSONObject().put("status", response.status).put("body", String(response.body)).toString()

    private fun failed(failure: RequestFailure): String = JSONObject().put("failure", failure.name).toString()

    companion object {
        @Volatile private var instance: LibraryRequests? = null

        fun shared(context: Context): LibraryRequests = instance ?: synchronized(this) {
            instance ?: LibraryRequests(context.applicationContext).also { instance = it }
        }
    }
}

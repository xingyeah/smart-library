package local.library.reader

import java.net.InetAddress
import java.net.ServerSocket
import java.util.concurrent.CopyOnWriteArrayList
import kotlin.concurrent.thread
import kotlin.system.measureTimeMillis
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

private const val TAILNET_BASE = "http://100.64.0.7:8765"
private const val PING_BODY = """{"ok":true,"app":"smart-library"}"""

/** Answers every request like the library's ping, after [delayMs], and records the request heads. */
private class FakeLibrary(private val delayMs: Long = 0) : AutoCloseable {
    private val socket = ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"))
    val heads = CopyOnWriteArrayList<String>()
    val port: Int = socket.localPort

    init {
        thread(isDaemon = true) {
            while (!socket.isClosed) {
                val client = try { socket.accept() } catch (error: java.net.SocketException) { break }
                client.use {
                    val reader = it.getInputStream().bufferedReader()
                    heads += generateSequence { reader.readLine()?.ifEmpty { null } }.joinToString("\n")
                    Thread.sleep(delayMs)
                    val answer = "HTTP/1.1 200 OK\r\nContent-Length: ${PING_BODY.length}\r\nConnection: close\r\n\r\n$PING_BODY"
                    it.getOutputStream().write(answer.toByteArray())
                }
            }
        }
    }

    override fun close() = socket.close()
}

private class FakeRoute(private val gatewayOnConnect: TailnetGateway?) : TailnetRoute {
    override var gateway: TailnetGateway? = null
    var connects = 0
    var disconnects = 0

    override suspend fun connect(): TailnetGateway? {
        connects += 1
        gateway = gatewayOnConnect
        return gateway
    }

    override suspend fun disconnect() {
        disconnects += 1
        gateway = null
    }
}

class TailnetRouteTest {
    private val library = FakeLibrary()
    private val silent = ServerSocket(0, 50, InetAddress.getByName("127.0.0.1"))

    @After fun closeServers() {
        library.close()
        silent.close()
    }

    /** A server that takes the connection and never answers, like a home address seen from another network. */
    private fun silentAddress(): String = "http://127.0.0.1:${silent.localPort}"

    /** A port nothing listens on. */
    private fun deadAddress(): String = ServerSocket(0).use { "http://127.0.0.1:${it.localPort}" }

    private fun client(route: TailnetRoute, vararg addresses: String) =
        ServerClient(ServerConfig.of(addresses.first(), "secret", addresses.toList()), route)

    @Test fun onlyTailscaleAddressesNeedTheTunnel() {
        assertTrue(isTailnetAddress(TAILNET_BASE))
        assertTrue(isTailnetAddress("http://100.127.255.254:8765"))
        listOf("http://100.63.0.1:8765", "http://100.128.0.1:8765", "http://192.168.1.5:8765", "http://mac.local:8765")
            .forEach { assertFalse(it, isTailnetAddress(it)) }
    }

    @Test fun tunnelStaysOffWhileTheHomeAddressAnswers() = runBlocking {
        val route = FakeRoute(null)
        val client = client(route, "http://127.0.0.1:${library.port}", TAILNET_BASE)
        assertTrue(client.probe())
        assertEquals(0, route.connects)
        assertEquals(1, route.disconnects)
    }

    @Test fun requestsGoThroughTheTunnelWhenNothingAnswersDirectly() = runBlocking {
        val route = FakeRoute(TailnetGateway(library.port, "key"))
        val client = client(route, deadAddress(), TAILNET_BASE)
        assertTrue(client.probe())
        assertEquals(TAILNET_BASE, client.activeBaseUrl)
        assertEquals(0, route.disconnects)
        client.get("/api/stats")
        val head = library.heads.last()
        assertTrue(head, head.startsWith("GET /api/stats "))
        assertTrue(head, "X-Tunnel-Key: key" in head && "X-Tunnel-Target: 100.64.0.7:8765" in head)
    }

    @Test fun appIsOfflineWhenTheTunnelCannotConnect() = runBlocking {
        val route = FakeRoute(null)
        assertFalse(client(route, deadAddress(), TAILNET_BASE).probe())
        assertEquals(1, route.connects)
    }

    @Test fun aSilentHomeAddressDoesNotHoldTheTunnelBack() = runBlocking {
        val route = FakeRoute(TailnetGateway(library.port, "key"))
        val client = client(route, silentAddress(), TAILNET_BASE)
        val tookMs = measureTimeMillis { assertTrue(client.probe()) }
        assertEquals(TAILNET_BASE, client.activeBaseUrl)
        assertTrue("took $tookMs ms", tookMs < 3_000)
    }

    @Test fun aSlowHomeAddressStillWinsWhenTheTunnelCannotConnect() = runBlocking {
        FakeLibrary(delayMs = 2_000).use { slowHome ->
            val route = FakeRoute(null)
            val home = "http://127.0.0.1:${slowHome.port}"
            val client = client(route, home, TAILNET_BASE)
            assertTrue(client.probe())
            assertEquals(home, client.activeBaseUrl)
            assertEquals(1, route.disconnects)
        }
    }
}

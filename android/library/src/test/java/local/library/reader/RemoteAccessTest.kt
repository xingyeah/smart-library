package local.library.reader

import java.util.concurrent.CopyOnWriteArrayList
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

private const val WAIT_MS = 5_000L

private class FakeMemory(override var isEnabled: Boolean, override var isLoggedIn: Boolean) : RemoteAccessMemory

private class FakeNode(@Volatile var state: NodeState) : TunnelNode {
    @Volatile var isClosed = false
    override val gateway = TailnetGateway(1, "key")
    override fun state(): NodeState = state
    override fun loginQrPng(): ByteArray = byteArrayOf(1)
    override fun onNetworkChange() = Unit
    override fun close() {
        isClosed = true
    }
}

class RemoteAccessTest {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val opened = CopyOnWriteArrayList<FakeNode>()
    private var firstState: NodeState = NodeState.Running
    private var hasNetwork = true

    @After fun stopScope() = scope.cancel()

    private fun remoteAccess(memory: RemoteAccessMemory, isInForeground: Boolean = true): RemoteAccess {
        val device = TunnelDevice({ hasNetwork }, { FakeNode(firstState).also { opened += it } })
        return RemoteAccess(memory, device, scope).also { if (isInForeground) it.onForeground() }
    }

    private suspend inline fun <reified S : RemoteAccessStatus> RemoteAccess.await(): S =
        withTimeout(WAIT_MS) { status.first { it is S } as S }

    @Test fun nodeNeverStartsUnlessItIsAllowed() = runBlocking {
        assertNull(remoteAccess(FakeMemory(isEnabled = false, isLoggedIn = true)).connect())
        assertNull(remoteAccess(FakeMemory(isEnabled = true, isLoggedIn = true), isInForeground = false).connect())
        hasNetwork = false
        assertNull(remoteAccess(FakeMemory(isEnabled = true, isLoggedIn = true)).connect())
        assertTrue(opened.isEmpty())
    }

    @Test fun loggedInDeviceWaitsUntilTheServerIsMissing() = runBlocking {
        val access = remoteAccess(FakeMemory(isEnabled = true, isLoggedIn = true))
        assertTrue(opened.isEmpty())
        assertNotNull(access.connect())
        assertEquals(1, opened.size)
        assertNotNull("a second probe uses the same node", access.connect())
        assertEquals(1, opened.size)
    }

    @Test fun nodeStopsWhenTheLibraryLeavesTheFrontAndStartsAgainLater() = runBlocking {
        val access = remoteAccess(FakeMemory(isEnabled = true, isLoggedIn = true))
        access.connect()
        access.onBackground()
        access.await<RemoteAccessStatus.Off>()
        assertTrue(opened.single().isClosed)
        assertNull(access.gateway)
        access.onForeground()
        assertNotNull(access.connect())
        assertEquals(2, opened.size)
    }

    @Test fun firstLoginAlsoWorksAtHome() = runBlocking {
        firstState = NodeState.NeedsLogin("https://login.example/a/1")
        val memory = FakeMemory(isEnabled = false, isLoggedIn = false)
        val access = remoteAccess(memory)
        access.setEnabled(true)
        assertEquals("https://login.example/a/1", access.await<RemoteAccessStatus.NeedsLogin>().url)
        // At home the server answers directly, which must not take the login code away
        access.disconnect()
        assertFalse(opened.single().isClosed)
        opened.single().state = NodeState.Running
        access.await<RemoteAccessStatus.Connected>()
        assertTrue(memory.isLoggedIn)
        access.disconnect()
        assertTrue(opened.single().isClosed)
    }

    @Test fun connectDoesNotWaitForAPersonToLogIn() = runBlocking {
        firstState = NodeState.NeedsLogin("https://login.example/a/1")
        val access = remoteAccess(FakeMemory(isEnabled = true, isLoggedIn = true))
        assertNull(withTimeout(WAIT_MS) { access.connect() })
    }

    @Test fun deviceThatWasRemovedAsksForALoginAgain() = runBlocking {
        firstState = NodeState.NeedsLogin("https://login.example/a/2")
        val memory = FakeMemory(isEnabled = true, isLoggedIn = true)
        val access = remoteAccess(memory)
        access.connect()
        access.await<RemoteAccessStatus.NeedsLogin>()
        assertFalse(memory.isLoggedIn)
        assertNull(access.gateway)
    }

    @Test fun switchingItOffClosesTheNode() = runBlocking {
        val memory = FakeMemory(isEnabled = true, isLoggedIn = true)
        val access = remoteAccess(memory)
        access.connect()
        access.setEnabled(false)
        access.await<RemoteAccessStatus.Off>()
        assertTrue(opened.single().isClosed)
        assertFalse(memory.isEnabled)
    }

    @Test fun missingNativeLibraryIsShownInsteadOfCrashing() = runBlocking {
        val device = TunnelDevice({ true }, { throw UnsatisfiedLinkError("no gojni") })
        val access = RemoteAccess(FakeMemory(isEnabled = true, isLoggedIn = true), device, scope)
        access.onForeground()
        assertNull(access.connect())
        assertEquals("no gojni", access.await<RemoteAccessStatus.Failed>().reason)
    }

    @Test fun nodeRunsUntilNobodyNeedsItAnyMore() = runBlocking {
        val access = remoteAccess(FakeMemory(isEnabled = true, isLoggedIn = true))
        access.connect()
        access.start("translation")
        access.onBackground()
        assertNotNull(access.connect())
        assertEquals("the translation keeps the node", 1, opened.size)
        access.stop("translation")
        access.await<RemoteAccessStatus.Off>()
        assertTrue(opened.single().isClosed)
    }
}

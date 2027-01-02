package local.library.reader

import android.util.Log
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.ExitTransition
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

private const val LOG_TAG = "BrowserScreen"
/** The connection notice shows this long; while offline the page itself keeps a small marker. */
private const val NOTICE_DURATION_MS = 3_000L
private val OVERLAY_BOTTOM_PADDING = 72.dp
/** Just under the 768 px where the page changes to its desktop layout. */
private val PHONE_LAYOUT_MAX_WIDTH = 767.dp

private enum class ConnectionNotice { OFFLINE, RECONNECTED }

/** The library page over the launch screen, with the download banner, connection notice and settings sheet. */
@Composable
fun BrowserScreen(connection: Connection, model: AppModel) {
    var isPageReady by remember { mutableStateOf(false) }
    var isShowingFallback by remember { mutableStateOf(false) }
    var reloadTrigger by remember { mutableStateOf(0) }
    val scope = rememberCoroutineScope()
    val hasChecked by connection.proxy.hasCheckedServer.collectAsStateWithLifecycle()
    val isOffline by connection.proxy.isOffline.collectAsStateWithLifecycle()
    val isShowingSettings by model.isShowingSettings.collectAsStateWithLifecycle()
    val context = LocalContext.current
    val triggerReconnect: () -> Unit = {
        isPageReady = false
        isShowingFallback = false
        scope.launch {
            withContext(Dispatchers.IO) { connection.proxy.checkServer() }
            reloadTrigger += 1
        }
    }
    LaunchedEffect(isOffline, isShowingFallback) {
        if (!isOffline && isShowingFallback) {
            isShowingFallback = false
            isPageReady = false
            reloadTrigger += 1
        }
    }
    val listener = remember(connection) {
        object : PageActionListener {
            override fun onPageAction(action: String, bookId: Int?) {
                if (action == "reconnect") {
                    triggerReconnect()
                    return
                }
                scope.launch { handleAction(action, bookId, connection, model, context) { isPageReady = true } }
            }
        }
    }

    Box(Modifier.fillMaxSize()) {
        // Android 11 ignores an app's portrait lock on a nearly square screen, and a 10-inch e-ink screen is one
        val pageSize = if (LocalEinkMode.current) Modifier.widthIn(max = PHONE_LAYOUT_MAX_WIDTH).fillMaxSize() else Modifier.fillMaxSize()
        LibraryWebView(
            connection = connection,
            model = model,
            actionListener = listener,
            onPageReady = { isPageReady = true },
            onShellFallback = { isShowingFallback = true },
            reloadTrigger = reloadTrigger,
            modifier = pageSize.align(Alignment.TopCenter),
        )
        BrowserOverlays(connection, isOffline, Modifier.align(Alignment.BottomCenter))
        AnimatedVisibility(visible = !isPageReady, exit = if (LocalEinkMode.current) ExitTransition.None else fadeOut()) {
            Box(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background)) {
                LaunchStatusScreen(launchStage(hasChecked, isOffline))
            }
        }
    }
    if (isShowingSettings) SettingsScreen(model, connection)
}

@Composable
private fun BrowserOverlays(connection: Connection, isOffline: Boolean, modifier: Modifier) {
    val downloadStatus by connection.downloader.status.collectAsStateWithLifecycle()
    val koreaderStatus by connection.koreaderOpener.status.collectAsStateWithLifecycle()
    val isDownloading = (downloadStatus != null && downloadStatus?.error == null) ||
        (koreaderStatus != null && koreaderStatus?.error == null)
    val view = LocalView.current
    DisposableEffect(view, isDownloading) {
        view.keepScreenOn = isDownloading
        onDispose { view.keepScreenOn = false }
    }
    var notice by remember { mutableStateOf<ConnectionNotice?>(null) }
    var lastIsOffline by remember { mutableStateOf(isOffline) }

    // Only a change shows a notice, not the state the screen starts in
    LaunchedEffect(isOffline) {
        if (isOffline == lastIsOffline) return@LaunchedEffect
        lastIsOffline = isOffline
        notice = if (isOffline) ConnectionNotice.OFFLINE else ConnectionNotice.RECONNECTED
        delay(NOTICE_DURATION_MS)
        notice = null
    }

    Column(
        modifier = modifier.padding(bottom = OVERLAY_BOTTOM_PADDING),
        verticalArrangement = Arrangement.spacedBy(8.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        downloadStatus?.let { DownloadBanner(it, onDismiss = connection.downloader::dismissError) }
        koreaderStatus?.let {
            DownloadBanner(
                it,
                onDismiss = connection.koreaderOpener::dismissError,
                onCancel = connection.koreaderOpener::cancel,
            )
        }
        notice?.let { ConnectionNoticeBadge(it) }
    }
}

@Composable
private fun ConnectionNoticeBadge(notice: ConnectionNotice) {
    Surface(
        shape = MaterialTheme.shapes.extraLarge,
        color = overlayColor(),
        border = overlayBorder(),
    ) {
        Text(
            text = stringResource(if (notice == ConnectionNotice.OFFLINE) R.string.notice_offline else R.string.notice_reconnected),
            style = MaterialTheme.typography.bodySmall,
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 6.dp),
        )
    }
}

private fun launchStage(hasCheckedServer: Boolean, isOffline: Boolean): LaunchStage = when {
    !hasCheckedServer -> LaunchStage.CONNECTING
    isOffline -> LaunchStage.OPENING_OFFLINE
    else -> LaunchStage.LOADING_SHELF
}

private suspend fun handleAction(
    action: String,
    bookId: Int?,
    connection: Connection,
    model: AppModel,
    context: android.content.Context,
    onReady: () -> Unit,
) {
    when {
        action == "settings" -> model.showSettings(true)
        action == "ready" -> {
            model.onReaderOpenChange(isOpen = false)
            onReady()
        }
        action == "readerOpen" -> model.onReaderOpenChange(isOpen = true)
        action == "readerClose" -> model.onReaderOpenChange(isOpen = false)
        action == "download" && bookId != null -> connection.downloader.download(bookId)
        action == "remove" && bookId != null -> withContext(Dispatchers.IO) { connection.downloader.remove(bookId) }
        action == "openInKoreader" && bookId != null -> connection.koreaderOpener.open(context, bookId)
        else -> Log.w(LOG_TAG, "Ignored page message: action=$action bookId=$bookId")
    }
}

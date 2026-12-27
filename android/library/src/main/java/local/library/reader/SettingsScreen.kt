package local.library.reader

import android.content.Context
import android.text.format.Formatter
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

private class DownloadedBook(val id: Int, val title: String?, val bytes: Long)

private data class SettingsData(
    val addresses: List<String> = emptyList(),
    val activeAddress: String? = null,
    val switchingTo: String? = null,
    val isOffline: Boolean = false,
    val readThroughBytes: Long = 0,
    val books: List<DownloadedBook> = emptyList(),
    val isSyncing: Boolean = false,
    val isVerifying: Boolean = false,
    val hasSavedToken: Boolean = false,
    val syncMessage: String? = null,
)

private class AddResult(val message: String, val isAdded: Boolean)

private class SettingsActions(
    val sync: () -> Unit,
    val addAddress: () -> Unit,
    val switchTo: (String) -> Unit,
    val removeAddress: (String) -> Unit,
    val changeServer: () -> Unit,
    val clearCache: () -> Unit,
    val removeBook: (Int) -> Unit,
)

/** Server addresses and downloaded books, opened from the "App 设置" button the page shows inside the app. */
@Composable
fun SettingsScreen(model: AppModel, connection: Connection) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var data by remember { mutableStateOf(SettingsData()) }
    var isAskingAddress by remember { mutableStateOf(false) }

    fun reload() {
        scope.launch {
            data = loadSettings(connection).copy(
                isSyncing = data.isSyncing, isVerifying = data.isVerifying, syncMessage = data.syncMessage,
                switchingTo = data.switchingTo,
            )
        }
    }
    fun addTyped(typed: String) {
        scope.launch {
            data = data.copy(isVerifying = true)
            val result = addTypedAddress(connection.client, typed, context)
            data = data.copy(isVerifying = false, syncMessage = result.message)
            reload()
            // The server may have moved: with every old address dead, the new one brings the app back online
            if (result.isAdded) model.refreshConnection()
        }
    }
    fun switchTo(address: String) {
        scope.launch {
            data = data.copy(switchingTo = address, syncMessage = null)
            val message = switchMessage(model, address, context)
            data = data.copy(switchingTo = null, syncMessage = message)
        }
    }
    LaunchedEffect(connection) { reload() }
    val activeAddress by connection.client.activeAddress.collectAsStateWithLifecycle()
    val isOffline by connection.proxy.isOffline.collectAsStateWithLifecycle()

    val actions = SettingsActions(
        sync = {
            scope.launch {
                data = data.copy(isSyncing = true)
                val message = syncAddresses(connection.client, context)
                data = data.copy(isSyncing = false, syncMessage = message)
                reload()
                model.refreshConnection()
            }
        },
        addAddress = { isAskingAddress = true },
        switchTo = ::switchTo,
        removeAddress = { address -> connection.client.removeAddress(address); reload() },
        changeServer = model::startServerChange,
        clearCache = { scope.launch { withContext(Dispatchers.IO) { connection.store.clearReadThrough() }; reload() } },
        removeBook = { id -> scope.launch { withContext(Dispatchers.IO) { connection.downloader.remove(id) }; reload() } },
    )

    if (isAskingAddress) AddAddressDialog(onAdd = ::addTyped, onDismiss = { isAskingAddress = false })

    SettingsFrame(onDismiss = { model.showSettings(false) }) {
        LazyColumn(contentPadding = PaddingValues(horizontal = 20.dp, vertical = 8.dp)) {
            item { SettingsHeader(onDone = { model.showSettings(false) }) }
            if (!model.isEinkModeFixed) item { EinkModeRow(model) }
            item { RemoteAccessRow(model.remoteAccess) }
            serverSection(data.copy(activeAddress = activeAddress, isOffline = isOffline), actions)
            cacheSection(data, actions, context)
            downloadedSection(data, actions, context)
            item { VersionFooter(context) }
        }
    }
}

/** A bottom sheet; on an e-ink screen a plain full page, since the sheet cannot open without sliding. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun SettingsFrame(onDismiss: () -> Unit, content: @Composable () -> Unit) {
    if (LocalEinkMode.current) {
        BackHandler(onBack = onDismiss)
        Surface(Modifier.fillMaxSize(), content = content)
        return
    }
    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
    ) { content() }
}

@Composable
private fun EinkModeRow(model: AppModel) {
    val isEinkMode by model.isEinkMode.collectAsStateWithLifecycle()
    Column(Modifier.padding(top = 12.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(R.string.settings_eink), modifier = Modifier.weight(1f))
            Switch(checked = isEinkMode, onCheckedChange = model::setEinkMode)
        }
        Footnote(stringResource(R.string.settings_eink_footer))
    }
}

@Composable
private fun AddAddressDialog(onAdd: (String) -> Unit, onDismiss: () -> Unit) {
    var typed by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(R.string.settings_add_title)) },
        text = {
            Column {
                Text(stringResource(R.string.settings_add_message))
                OutlinedTextField(
                    value = typed,
                    onValueChange = { typed = it },
                    placeholder = { Text(stringResource(R.string.settings_add_hint)) },
                    singleLine = true,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri),
                )
            }
        },
        confirmButton = {
            TextButton(onClick = { onAdd(typed); onDismiss() }) { Text(stringResource(R.string.settings_add_confirm)) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.dialog_cancel)) } },
    )
}

@Composable
private fun SettingsHeader(onDone: () -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(stringResource(R.string.settings_title), style = MaterialTheme.typography.titleLarge, modifier = Modifier.weight(1f))
        TextButton(onClick = onDone) { Text(stringResource(R.string.settings_done)) }
    }
}

private fun LazyListScope.serverSection(data: SettingsData, actions: SettingsActions) {
    item { SectionTitle(R.string.settings_servers) }
    items(data.addresses) { address ->
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(
                address,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f)
                    .clickable(enabled = data.switchingTo == null) { actions.switchTo(address) }
                    .padding(vertical = 14.dp),
            )
            addressState(address, data)?.let {
                Text(stringResource(it), color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            if (data.addresses.size > 1) {
                TextButton(onClick = { actions.removeAddress(address) }) { Text(stringResource(R.string.settings_delete)) }
            }
        }
    }
    item {
        TextButton(onClick = actions.sync, enabled = !data.isSyncing && !data.isVerifying) {
            Text(stringResource(if (data.isSyncing) R.string.settings_syncing else R.string.settings_sync))
        }
    }
    if (data.hasSavedToken) item {
        TextButton(onClick = actions.addAddress, enabled = !data.isSyncing && !data.isVerifying) {
            Text(stringResource(if (data.isVerifying) R.string.settings_adding else R.string.settings_add))
        }
    }
    item {
        TextButton(onClick = actions.changeServer) {
            Text(stringResource(R.string.settings_change_server), color = MaterialTheme.colorScheme.error)
        }
    }
    item { Footnote(data.syncMessage ?: stringResource(R.string.settings_servers_footer)) }
}

private fun addressState(address: String, data: SettingsData): Int? = when {
    address == data.switchingTo -> R.string.settings_switching
    address != data.activeAddress -> null
    data.isOffline -> R.string.settings_offline
    else -> R.string.settings_in_use
}

private fun LazyListScope.cacheSection(data: SettingsData, actions: SettingsActions, context: Context) {
    item {
        val size = Formatter.formatFileSize(context, data.readThroughBytes)
        TextButton(onClick = actions.clearCache, enabled = data.readThroughBytes > 0) {
            Text(stringResource(R.string.settings_clear_cache, size))
        }
    }
    item {
        val limit = Formatter.formatFileSize(context, OfflineStore.READ_THROUGH_LIMIT)
        Footnote(stringResource(R.string.settings_cache_footer, limit))
    }
}

private fun LazyListScope.downloadedSection(data: SettingsData, actions: SettingsActions, context: Context) {
    item {
        val total = Formatter.formatFileSize(context, data.books.sumOf { it.bytes })
        Text(
            stringResource(R.string.settings_downloaded, data.books.size, total),
            style = MaterialTheme.typography.titleSmall,
            modifier = Modifier.padding(top = 16.dp),
        )
    }
    if (data.books.isEmpty()) item { Footnote(stringResource(R.string.settings_downloaded_empty)) }
    items(data.books, key = { it.id }) { book ->
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(
                text = book.title ?: stringResource(R.string.settings_book_fallback_title, book.id),
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
            Text(Formatter.formatFileSize(context, book.bytes), color = MaterialTheme.colorScheme.onSurfaceVariant)
            TextButton(onClick = { actions.removeBook(book.id) }) { Text(stringResource(R.string.settings_delete)) }
        }
    }
}

@Composable
private fun SectionTitle(titleRes: Int) {
    Text(stringResource(titleRes), style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(top = 12.dp))
}

@Composable
internal fun Footnote(text: String) {
    Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
}

@Suppress("DEPRECATION")
@Composable
private fun VersionFooter(context: Context) {
    val info = remember(context) { context.packageManager.getPackageInfo(context.packageName, 0) }
    val code = if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.P) info.longVersionCode else info.versionCode.toLong()
    Column(Modifier.padding(top = 16.dp, bottom = 8.dp)) {
        Footnote(stringResource(R.string.settings_version, info.versionName.orEmpty(), code))
    }
}

private suspend fun loadSettings(connection: Connection): SettingsData = withContext(Dispatchers.IO) {
    val store = connection.store
    SettingsData(
        addresses = connection.client.config.addresses,
        hasSavedToken = connection.client.config.token.isNotEmpty(),
        readThroughBytes = store.readThroughSize(),
        books = store.details().map { detail ->
            val id = detail.optInt("id")
            DownloadedBook(id, detail.optString("title").ifEmpty { null }, store.sizeOfBook(id))
        },
    )
}

private suspend fun switchMessage(model: AppModel, address: String, context: Context): String {
    val answer = model.switchTo(address)
    val isTunnelMissing = isTailnetAddress(address) && model.remoteAccess.gateway == null
    val text = when {
        answer == PingAnswer.LIBRARY -> R.string.settings_switch_done
        isTunnelMissing -> R.string.settings_switch_needs_tunnel
        answer == PingAnswer.SILENT -> R.string.settings_switch_silent
        else -> R.string.settings_switch_unreachable
    }
    return context.getString(text, address)
}

private suspend fun syncAddresses(client: ServerClient, context: Context): String = withContext(Dispatchers.IO) {
    if (!client.probe()) return@withContext context.getString(R.string.settings_sync_unreachable)
    val reported = client.fetchReportedAddresses()
        ?: return@withContext context.getString(R.string.settings_sync_no_addresses)
    val added = client.addAddresses(reported)
    if (added > 0) context.getString(R.string.settings_sync_added, added) else context.getString(R.string.settings_sync_unchanged)
}

private suspend fun addTypedAddress(client: ServerClient, typed: String, context: Context): AddResult =
    withContext(Dispatchers.IO) {
        val address = ServerConfig.addressFromTyped(typed)
            ?: return@withContext AddResult(context.getString(R.string.settings_add_invalid), isAdded = false)
        val outcome = client.addVerifiedAddress(address)
        val text = when (outcome) {
            AddAddressOutcome.Added -> context.getString(R.string.settings_add_added, address)
            AddAddressOutcome.AlreadyKnown -> context.getString(R.string.settings_add_known)
            AddAddressOutcome.TokenRejected -> context.getString(R.string.settings_add_token_rejected)
            AddAddressOutcome.Unreachable -> context.getString(R.string.settings_add_unreachable, address)
            is AddAddressOutcome.UnexpectedStatus -> context.getString(R.string.settings_add_status, outcome.status)
        }
        AddResult(text, isAdded = outcome == AddAddressOutcome.Added)
    }

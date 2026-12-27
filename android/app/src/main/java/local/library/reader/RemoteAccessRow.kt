package local.library.reader

import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle

private val QR_SIZE = 220.dp

/** The switch for reaching the server from outside, the state of the tunnel and, once, its login code. */
@Composable
fun RemoteAccessRow(remoteAccess: RemoteAccess) {
    val isEnabled by remoteAccess.isEnabled.collectAsStateWithLifecycle()
    val status by remoteAccess.status.collectAsStateWithLifecycle()
    Column(Modifier.padding(top = 12.dp)) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(R.string.settings_remote), modifier = Modifier.weight(1f))
            Switch(checked = isEnabled, onCheckedChange = remoteAccess::setEnabled)
        }
        Footnote(if (isEnabled) statusText(status) else stringResource(R.string.settings_remote_footer))
        (status as? RemoteAccessStatus.NeedsLogin)?.let { LoginCode(it) }
    }
}

@Composable
private fun statusText(status: RemoteAccessStatus): String = when (status) {
    is RemoteAccessStatus.Off -> stringResource(R.string.remote_off)
    is RemoteAccessStatus.Connecting -> stringResource(R.string.remote_connecting)
    is RemoteAccessStatus.Connected -> stringResource(R.string.remote_connected)
    is RemoteAccessStatus.NeedsLogin -> stringResource(R.string.remote_needs_login)
    is RemoteAccessStatus.Failed -> stringResource(R.string.remote_failed, status.reason)
}

@Composable
private fun LoginCode(login: RemoteAccessStatus.NeedsLogin) {
    val code = remember(login) { BitmapFactory.decodeByteArray(login.qrPng, 0, login.qrPng.size).asImageBitmap() }
    Image(code, contentDescription = stringResource(R.string.remote_qr), modifier = Modifier.padding(vertical = 8.dp).size(QR_SIZE))
    Footnote(login.url)
}

package local.library.reader

import android.os.Bundle
import android.util.Log
import androidx.activity.addCallback
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import local.library.reader.embedded.R

private const val LOG_TAG = "EmbeddedLibraryActivity"
private val BAR_HEIGHT = 48.dp

/** The library as a column of KOReader: always in e-ink mode, with a bar that leads back to KOReader's shelf. */
class EmbeddedLibraryActivity : LibraryActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        model.fixEinkMode()
        super.onCreate(savedInstanceState)
        // Handlers of the page and the settings are added later, so they come first
        onBackPressedDispatcher.addCallback(this) { showShelf() }
    }

    /** Without system bars, like KOReader: bars that come and go with every switch leave traces on its shelf. */
    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (!hasFocus) return
        WindowCompat.getInsetsController(window, window.decorView).apply {
            systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
            hide(WindowInsetsCompat.Type.systemBars())
        }
    }

    @Composable
    override fun TopBar() {
        val isReaderOpen by model.isReaderOpen.collectAsStateWithLifecycle()
        if (isReaderOpen) return
        Row(Modifier.fillMaxWidth().height(BAR_HEIGHT), verticalAlignment = Alignment.CenterVertically) {
            Text(
                stringResource(R.string.embedded_shelf),
                style = MaterialTheme.typography.titleMedium,
                modifier = Modifier.clickable(onClick = ::showShelf).padding(horizontal = 16.dp, vertical = 12.dp),
            )
            Text(
                stringResource(R.string.embedded_library),
                style = MaterialTheme.typography.titleLarge,
                fontWeight = FontWeight.Bold,
                modifier = Modifier.padding(horizontal = 16.dp),
            )
        }
        HorizontalDivider(color = MaterialTheme.colorScheme.outline)
    }

    /** Brings KOReader to the front; this activity stays as it is, so the library reopens where it was left. */
    private fun showShelf() {
        val intent = packageManager.getLaunchIntentForPackage(packageName)
        if (intent == null) {
            Log.w(LOG_TAG, "No launcher activity: package=$packageName")
            finish()
            return
        }
        startActivity(intent)
    }
}

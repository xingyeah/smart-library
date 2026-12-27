package local.library.reader

import android.content.pm.ActivityInfo
import android.graphics.Color
import android.graphics.drawable.ColorDrawable
import android.os.Bundle
import android.view.KeyEvent
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.ui.Modifier
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.launch

/** The library on a screen of its own; see `MainActivity` of the phone app and `EmbeddedLibraryActivity` in KOReader. */
abstract class LibraryActivity : ComponentActivity() {
    protected val model: AppModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        lifecycleScope.launch {
            model.isEinkMode.collect { isEinkMode -> if (isEinkMode) showAsEink() else showAsPhone() }
        }
        setContent {
            val isEinkMode by model.isEinkMode.collectAsStateWithLifecycle()
            LibraryTheme(isEinkMode) { RootScreen(model) { TopBar() } }
        }
    }

    // Not a LifecycleEventEffect: on a slow e-reader the first frame comes after the server probe asks for the tunnel
    override fun onStart() {
        super.onStart()
        model.remoteAccess.onForeground()
    }

    override fun onStop() {
        model.remoteAccess.onBackground()
        super.onStop()
    }

    /** Shown above the library page. */
    @Composable
    protected open fun TopBar() = Unit

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        val step = pageStepFor(event.keyCode)
        if (step == null || !model.canTurnPages()) return super.dispatchKeyEvent(event)
        // A held key repeats faster than an e-ink screen can refresh, so only the press itself counts
        if (event.action == KeyEvent.ACTION_DOWN && event.repeatCount == 0) model.turnPage(step)
        return true
    }

    private fun showAsPhone() {
        requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
        window.setBackgroundDrawable(ColorDrawable(PAGE_BACKGROUND_ARGB))
        val barStyle = SystemBarStyle.dark(PAGE_BACKGROUND_ARGB)
        enableEdgeToEdge(statusBarStyle = barStyle, navigationBarStyle = barStyle)
    }

    private fun showAsEink() {
        // A 10-inch screen on its side is wider than the page's 768 px phone limit and would get the desktop layout
        requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_PORTRAIT
        window.setBackgroundDrawable(ColorDrawable(Color.WHITE))
        val barStyle = SystemBarStyle.light(scrim = Color.WHITE, darkScrim = Color.BLACK)
        enableEdgeToEdge(statusBarStyle = barStyle, navigationBarStyle = barStyle)
    }
}

@Composable
private fun RootScreen(model: AppModel, topBar: @Composable () -> Unit) {
    val connection by model.connection.collectAsStateWithLifecycle()
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { model.refreshConnection() }

    Box(Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background).systemBarsPadding().imePadding()) {
        val current = connection
        Column {
            topBar()
            Box(Modifier.weight(1f)) {
                if (current == null) ConnectScreen(model) else key(current) { BrowserScreen(current, model) }
            }
        }
    }
}

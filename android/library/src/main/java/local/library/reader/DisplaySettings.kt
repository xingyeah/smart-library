package local.library.reader

import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

private const val PREFS_NAME = "display"
private const val EINK_MODE_KEY = "einkMode"

/** How this device shows the library; kept on the device, since the same server also serves phones. */
class DisplaySettings(context: Context) {
    private val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
    private val einkModeState = MutableStateFlow(prefs.getBoolean(EINK_MODE_KEY, false))

    /** See docs/designs/eink-mode.md for what the mode changes. */
    val isEinkMode: StateFlow<Boolean> = einkModeState

    fun setEinkMode(isEinkMode: Boolean) {
        prefs.edit().putBoolean(EINK_MODE_KEY, isEinkMode).apply()
        einkModeState.value = isEinkMode
    }
}

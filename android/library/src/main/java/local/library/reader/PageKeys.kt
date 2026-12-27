package local.library.reader

import android.view.KeyEvent

/** Screens a key turns in the e-ink reader: 1 forward, -1 back, null for keys that have nothing to do with it. */
fun pageStepFor(keyCode: Int): Int? = when (keyCode) {
    KeyEvent.KEYCODE_VOLUME_DOWN, KeyEvent.KEYCODE_PAGE_DOWN -> 1
    KeyEvent.KEYCODE_VOLUME_UP, KeyEvent.KEYCODE_PAGE_UP -> -1
    else -> null
}

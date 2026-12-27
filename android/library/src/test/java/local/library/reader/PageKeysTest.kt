package local.library.reader

import android.view.KeyEvent
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PageKeysTest {
    @Test
    fun volumeAndPageKeysTurnScreens() {
        assertEquals(1, pageStepFor(KeyEvent.KEYCODE_VOLUME_DOWN))
        assertEquals(1, pageStepFor(KeyEvent.KEYCODE_PAGE_DOWN))
        assertEquals(-1, pageStepFor(KeyEvent.KEYCODE_VOLUME_UP))
        assertEquals(-1, pageStepFor(KeyEvent.KEYCODE_PAGE_UP))
    }

    @Test
    fun otherKeysKeepTheirJob() {
        assertNull(pageStepFor(KeyEvent.KEYCODE_BACK))
        assertNull(pageStepFor(KeyEvent.KEYCODE_ENTER))
    }
}

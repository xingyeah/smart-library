package local.library.reader

import androidx.compose.foundation.BorderStroke
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.LocalRippleConfiguration
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp

const val PAGE_BACKGROUND_ARGB = 0xFF0F1117.toInt()
private const val OVERLAY_ALPHA = 0.92f

/** Same as the page's `--bg` colour in frontend/index.html, so the system bars and safe areas match the page. */
private val PAGE_BACKGROUND = Color(PAGE_BACKGROUND_ARGB)

private val PHONE_COLORS = darkColorScheme(
    primary = ACCENT_COLOR,
    onPrimary = Color.White,
    background = PAGE_BACKGROUND,
    surface = PAGE_BACKGROUND,
)

/** Only black and white: an e-ink screen dithers every grey and tint into dots (the 墨水屏 section of DESIGN.md). */
private val EINK_COLORS = lightColorScheme(
    primary = Color.Black,
    onPrimary = Color.White,
    background = Color.White,
    onBackground = Color.Black,
    surface = Color.White,
    onSurface = Color.Black,
    surfaceVariant = Color.White,
    onSurfaceVariant = Color.Black,
    surfaceContainerHigh = Color.White,
    surfaceContainerHighest = Color.White,
    outline = Color.Black,
    outlineVariant = Color.Black,
    error = Color.Black,
)

val LocalEinkMode = staticCompositionLocalOf { false }

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun LibraryTheme(isEinkMode: Boolean, content: @Composable () -> Unit) {
    val colors = if (isEinkMode) EINK_COLORS else PHONE_COLORS
    // Every ripple frame would be one more refresh of an e-ink screen
    val ripple = if (isEinkMode) null else LocalRippleConfiguration.current
    CompositionLocalProvider(LocalEinkMode provides isEinkMode, LocalRippleConfiguration provides ripple) {
        MaterialTheme(colorScheme = colors) {
            // Without a Surface, Text falls back to black on the dark page
            Surface(color = colors.background, contentColor = colors.onBackground, content = content)
        }
    }
}

/** Ground of the banners that float over the page. */
@Composable
fun overlayColor(): Color {
    val color = MaterialTheme.colorScheme.surfaceVariant
    return if (LocalEinkMode.current) color else color.copy(alpha = OVERLAY_ALPHA)
}

/** On an e-ink screen the banners have the page's own white ground, so a line sets them apart. */
@Composable
fun overlayBorder(): BorderStroke? =
    if (LocalEinkMode.current) BorderStroke(1.dp, MaterialTheme.colorScheme.outline) else null

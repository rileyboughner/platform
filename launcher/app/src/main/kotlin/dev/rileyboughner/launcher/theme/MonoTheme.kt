package dev.rileyboughner.launcher.theme

import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp

/**
 * The launcher's theme, matched to the computer side panels
 * (`dotfiles/config/quickshell/shell.qml`). The panels render the active
 * pywal theme -- background, foreground, muted (color8), accent (color4),
 * red (color1) -- so this theme does the same, from the synced theme's
 * full palette ([paletteFor]) instead of fixed black/white.
 *
 * Color roles (same mapping as the panels):
 * - background / surface = theme background (panel `colBg`)
 * - onBackground / onSurface = theme foreground (panel `colFg`)
 * - onSurfaceVariant / outline = theme muted (panel `colMuted`: borders,
 *   dividers, secondary text)
 * - primary / secondary = theme accent (panel `colAccent`: active rows,
 *   highlights, switch thumbs)
 * - error = theme red (panel `colRed`)
 *
 * Typography: the panels use JetBrainsMono Nerd Font at 14px. Android has
 * no bundled copy of that font, so this uses the system monospace family
 * for the same feel -- every text style renders monospace.
 *
 * Shapes: the panels use radius 10 for the panel and radius 6 for inner
 * rows, so the theme shapes are 10dp (medium/large) and 6dp (small).
 *
 * This is shared by the phone/tablet UI and the TV UI. The TV draws the
 * synced wallpaper bitmap behind its tiles, so the background role matters
 * less there, but the text and accent roles follow the theme the same way.
 */
@Composable
fun MonoLauncherTheme(palette: SyncedTheme = paletteFor(null), content: @Composable () -> Unit) {
    val colors = darkColorScheme(
        background = palette.background,
        surface = palette.background,
        surfaceVariant = palette.background,
        onBackground = palette.foreground,
        onSurface = palette.foreground,
        onSurfaceVariant = palette.muted,
        primary = palette.accent,
        onPrimary = palette.background,
        secondary = palette.accent,
        onSecondary = palette.background,
        error = palette.red,
        onError = palette.background,
        outline = palette.muted,
    )
    MaterialTheme(
        colorScheme = colors,
        typography = MonoTypography,
        shapes = PanelShapes,
        content = content,
    )
}

/** Every text style in the system monospace family, matching the panels' JetBrainsMono feel. */
private val MonoTypography: Typography
    get() {
        val base = Typography()
        return Typography(
            displayLarge = base.displayLarge.copy(fontFamily = FontFamily.Monospace),
            displayMedium = base.displayMedium.copy(fontFamily = FontFamily.Monospace),
            displaySmall = base.displaySmall.copy(fontFamily = FontFamily.Monospace),
            headlineLarge = base.headlineLarge.copy(fontFamily = FontFamily.Monospace),
            headlineMedium = base.headlineMedium.copy(fontFamily = FontFamily.Monospace),
            headlineSmall = base.headlineSmall.copy(fontFamily = FontFamily.Monospace),
            titleLarge = base.titleLarge.copy(fontFamily = FontFamily.Monospace),
            titleMedium = base.titleMedium.copy(fontFamily = FontFamily.Monospace),
            titleSmall = base.titleSmall.copy(fontFamily = FontFamily.Monospace),
            bodyLarge = base.bodyLarge.copy(fontFamily = FontFamily.Monospace),
            bodyMedium = base.bodyMedium.copy(fontFamily = FontFamily.Monospace),
            bodySmall = base.bodySmall.copy(fontFamily = FontFamily.Monospace),
            labelLarge = base.labelLarge.copy(fontFamily = FontFamily.Monospace),
            labelMedium = base.labelMedium.copy(fontFamily = FontFamily.Monospace),
            labelSmall = base.labelSmall.copy(fontFamily = FontFamily.Monospace),
        )
    }

/** Panel corner radii: 10dp for panels, 6dp for inner rows. */
private val PanelShapes = Shapes(
    extraSmall = RoundedCornerShape(6.dp),
    small = RoundedCornerShape(6.dp),
    medium = RoundedCornerShape(10.dp),
    large = RoundedCornerShape(10.dp),
    extraLarge = RoundedCornerShape(10.dp),
)

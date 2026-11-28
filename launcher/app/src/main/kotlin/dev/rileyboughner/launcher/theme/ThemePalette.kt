package dev.rileyboughner.launcher.theme

import androidx.compose.ui.graphics.Color

/**
 * The 11 themes in `dotfiles/config/themes` (one JSON file per theme), read
 * directly from those files (never invented here) -- `key` is the theme's
 * filename stem, which is exactly the string the theme-sync hub stores in a
 * state document's `theme` field (see `dotfiles/scripts/lib/theme-common.sh`'s
 * `theme_resolve` and `boner theme set`).
 *
 * Each entry carries the same five roles the computer side panels
 * (`dotfiles/config/quickshell/shell.qml`) read from pywal's
 * `~/.cache/wal/colors.json`, so the launcher renders the same look as the
 * panels for the active theme:
 * - `background` = `special.background` (panel `colBg`)
 * - `foreground` = `special.foreground` (panel `colFg`)
 * - `muted` = `colors.color8` (panel `colMuted`, borders / secondary text)
 * - `accent` = `colors.color4` (panel `colAccent`)
 * - `red` = `colors.color1` (panel `colRed`, errors)
 *
 * One exception: solarized-dark's `color8` is `#001e26`, identical to its
 * background, so it would be invisible as a border or muted text. Its
 * `muted` here is `colors.color10` (`#465a61`) instead -- a visible gray
 * from the same theme -- so dividers and secondary text stay readable.
 *
 * Graphite uses its literal `color4` (`#c9c9c9`) as the accent, matching
 * the panels. Its background/foreground (`#0b0b0c` / `#e6e6e6`) keep it
 * the launcher's near-black-and-white default.
 */
data class SyncedTheme(
    val key: String,
    val displayName: String,
    val background: Color,
    val foreground: Color,
    val muted: Color,
    val accent: Color,
    val red: Color,
)

val SYNCED_THEMES: List<SyncedTheme> = listOf(
    SyncedTheme("graphite", "Graphite", Color(0xFF0B0B0C), Color(0xFFE6E6E6), Color(0xFF3A3A3A), Color(0xFFC9C9C9), Color(0xFF5E5E5E)),
    SyncedTheme("catppuccin-mocha", "Catppuccin Mocha", Color(0xFF1E1E2E), Color(0xFFCDD6F4), Color(0xFF585B70), Color(0xFF89B4FA), Color(0xFFF38BA8)),
    SyncedTheme("dracula", "Dracula", Color(0xFF282A36), Color(0xFFF8F8F2), Color(0xFF6272A4), Color(0xFFBD93F9), Color(0xFFFF5555)),
    SyncedTheme("everforest-dark", "Everforest Dark", Color(0xFF2F383E), Color(0xFFD3C6AA), Color(0xFF404C51), Color(0xFF7FBBB3), Color(0xFFE67E80)),
    SyncedTheme("gruvbox-dark", "Gruvbox Dark", Color(0xFF282828), Color(0xFFEBDBB2), Color(0xFF7C6F64), Color(0xFF458588), Color(0xFFCC241D)),
    SyncedTheme("kanagawa", "Kanagawa", Color(0xFF1F1F28), Color(0xFFDCD7BA), Color(0xFF727169), Color(0xFF7E9CD8), Color(0xFFC34043)),
    SyncedTheme("nord", "Nord", Color(0xFF2E3440), Color(0xFFD8DEE9), Color(0xFF4C566A), Color(0xFF81A1C1), Color(0xFFBF616A)),
    SyncedTheme("one-dark", "One Dark", Color(0xFF282C34), Color(0xFF979EAB), Color(0xFF393E48), Color(0xFF61AFEF), Color(0xFFE06C75)),
    SyncedTheme("rose-pine", "Rose Pine", Color(0xFF191724), Color(0xFFE0DEF4), Color(0xFF6E6A86), Color(0xFF9CCFD8), Color(0xFFEB6F92)),
    SyncedTheme("solarized-dark", "Solarized Dark", Color(0xFF001E26), Color(0xFF708183), Color(0xFF465A61), Color(0xFF2075C7), Color(0xFFD01B24)),
    SyncedTheme("tokyo-night", "Tokyo Night", Color(0xFF1A1B26), Color(0xFFC0CAF5), Color(0xFF414868), Color(0xFF7AA2F7), Color(0xFFF7768E)),
)

private val SYNCED_THEMES_BY_KEY = SYNCED_THEMES.associateBy { it.key }

const val DEFAULT_SYNCED_THEME_KEY = "graphite"

/** Full palette for a theme key, falling back to Graphite for an unpinned/unknown/null key -- there is no "auto" concept on the launcher. */
fun paletteFor(themeKey: String?): SyncedTheme =
    SYNCED_THEMES_BY_KEY[themeKey] ?: SYNCED_THEMES_BY_KEY[DEFAULT_SYNCED_THEME_KEY]!!

/** Accent only, for callers that need just the highlight color. */
fun accentColorFor(themeKey: String?): Color = paletteFor(themeKey).accent

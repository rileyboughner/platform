package dev.rileyboughner.launcher.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp

/**
 * The one visual building block of this launcher: a large text row, no
 * icon. Used for favorites, the all-apps list, and nav rows (All apps,
 * Settings) alike — see the restyle notes in [dev.rileyboughner.launcher.theme.MonoLauncherTheme].
 *
 * `compact` renders the same row at panel size (14sp text, 8dp vertical
 * padding) for the Settings screens, which otherwise read oversized
 * next to the 14px panels; the main-page lists keep the large default.
 */
@Composable
fun AppTextRow(
    label: String,
    onClick: () -> Unit,
    badgeCount: Int = 0,
    compact: Boolean = false,
    modifier: Modifier = Modifier,
) {
    Row(
        modifier = modifier
            .fillMaxWidth()
            .clickable(onClick = onClick)
            .padding(
                horizontal = if (compact) 16.dp else 24.dp,
                vertical = if (compact) 8.dp else 18.dp,
            ),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = label,
            style = if (compact) MaterialTheme.typography.bodyMedium else MaterialTheme.typography.headlineSmall,
            color = MaterialTheme.colorScheme.onBackground,
            maxLines = 1,
            modifier = Modifier.weight(1f),
        )
        NotificationBadge(count = badgeCount)
    }
}

/** Dark-gray hairline separator, per the monochrome restyle — no other line/shadow decoration. */
@Composable
fun HairlineDivider(modifier: Modifier = Modifier) {
    HorizontalDivider(
        modifier = modifier.fillMaxWidth(),
        thickness = 1.dp,
        color = MaterialTheme.colorScheme.outline,
    )
}

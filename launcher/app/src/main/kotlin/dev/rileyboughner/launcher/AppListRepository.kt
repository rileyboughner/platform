package dev.rileyboughner.launcher

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.drawable.Drawable
import dev.rileyboughner.launcher.shortcuts.PinnedShortcuts

/** One launchable app, as shown in the phone/tablet grid or TV row. */
data class LauncherAppInfo(
    val packageName: String,
    val label: String,
    val icon: Drawable,
    /** Badge count stub — real unread/notification counts are out of scope for this skeleton. */
    val badgeCount: Int = 0,
)

/**
 * Queries installed, launchable apps via [PackageManager], merged with
 * accepted pinned/legacy shortcuts (see shortcuts/PinnedShortcuts.kt).
 * Shortcut entries carry synthetic packageName keys ("pinned:<pkg>:<id>"
 * / "legacy:<name>") so favorites and list keys keep working, and are
 * deduped against launchable apps by label — an installed WebAPK is a
 * real package and must not also appear as its pinned shortcut.
 */
class AppListRepository(private val context: Context) {

    fun getLaunchableApps(): List<LauncherAppInfo> {
        val packageManager = context.packageManager
        val mainIntent = Intent(Intent.ACTION_MAIN).apply {
            addCategory(Intent.CATEGORY_LAUNCHER)
        }

        val apps = packageManager.queryIntentActivities(mainIntent, 0)
            .map { resolveInfo ->
                LauncherAppInfo(
                    packageName = resolveInfo.activityInfo.packageName,
                    label = resolveInfo.loadLabel(packageManager).toString(),
                    icon = resolveInfo.loadIcon(packageManager),
                )
            }
            .distinctBy { it.packageName }

        val appLabels = apps.mapTo(HashSet()) { it.label.lowercase() }
        val fallbackIcon = runCatching {
            packageManager.getApplicationIcon(context.packageName)
        }.getOrNull()

        val pinned = PinnedShortcuts.resolvePinned(context)
            .filter { (record, _) -> record.label.lowercase() !in appLabels }
            .mapNotNull { (record, icon) ->
                val resolvedIcon = icon ?: fallbackIcon ?: return@mapNotNull null
                LauncherAppInfo(
                    packageName = "${PinnedShortcuts.PINNED_PREFIX}${record.packageName}:${record.shortcutId}",
                    label = record.label,
                    icon = resolvedIcon,
                )
            }

        val legacy = PinnedShortcuts.legacyRecords(context)
            .filter { it.name.lowercase() !in appLabels }
            .mapNotNull { record ->
                val icon = fallbackIcon ?: return@mapNotNull null
                LauncherAppInfo(
                    packageName = "${PinnedShortcuts.LEGACY_PREFIX}${record.name}",
                    label = record.name,
                    icon = icon,
                )
            }

        return (apps + pinned + legacy).sortedBy { it.label.lowercase() }
    }

    fun launchApp(packageName: String) {
        when {
            packageName.startsWith(PinnedShortcuts.PINNED_PREFIX) -> {
                val rest = packageName.removePrefix(PinnedShortcuts.PINNED_PREFIX)
                val sep = rest.indexOf(':')
                if (sep > 0) {
                    PinnedShortcuts.launchPinned(
                        context,
                        rest.substring(0, sep),
                        rest.substring(sep + 1),
                    )
                }
            }
            packageName.startsWith(PinnedShortcuts.LEGACY_PREFIX) -> {
                PinnedShortcuts.launchLegacy(
                    context,
                    packageName.removePrefix(PinnedShortcuts.LEGACY_PREFIX),
                )
            }
            else -> {
                val launchIntent = context.packageManager.getLaunchIntentForPackage(packageName)
                    ?: return
                launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                context.startActivity(launchIntent)
            }
        }
    }
}

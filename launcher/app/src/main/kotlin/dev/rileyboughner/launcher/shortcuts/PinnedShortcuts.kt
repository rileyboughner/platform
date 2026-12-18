package dev.rileyboughner.launcher.shortcuts

import android.content.Context
import android.content.Intent
import android.content.pm.LauncherApps
import android.content.pm.ShortcutInfo
import android.graphics.drawable.Drawable
import android.os.Process
import org.json.JSONArray
import org.json.JSONObject

/**
 * Pinned-shortcut support (2026-12-18, Riley: Chrome hid "Install /
 * Add to Home screen" for every site because Boner declared no
 * pin-shortcut handler, so ShortcutManager.isRequestPinShortcutSupported()
 * returned false).
 *
 * Two intake paths:
 *  - Modern: [PinShortcutActivity] handles
 *    LauncherApps.ACTION_CONFIRM_PIN_SHORTCUT, accepts the
 *    PinItemRequest, and records (package, shortcut id) here.
 *  - Legacy: [InstallShortcutReceiver] handles the pre-Oreo
 *    com.android.launcher.action.INSTALL_SHORTCUT broadcast and records
 *    (name, intent URI) here.
 *
 * Accepted shortcuts are merged into the app list by AppListRepository
 * (deduped against launchable apps by label, so an installed WebAPK —
 * which is a real launchable package — doesn't show twice) and launched
 * via LauncherApps.startShortcut / the stored legacy intent.
 */
object PinnedShortcuts {

    private const val PREFS = "pinned_shortcuts"
    private const val KEY_PINNED = "pinned"   // [{package,id,label}]
    private const val KEY_LEGACY = "legacy"   // [{name,intentUri}]

    /** Synthetic packageName keys used in LauncherAppInfo for shortcuts. */
    const val PINNED_PREFIX = "pinned:"
    const val LEGACY_PREFIX = "legacy:"

    data class PinnedRecord(val packageName: String, val shortcutId: String, val label: String)
    data class LegacyRecord(val name: String, val intentUri: String)

    fun recordPinned(context: Context, info: ShortcutInfo) {
        val label = (info.shortLabel ?: info.longLabel ?: info.id).toString()
        val records = pinnedRecords(context)
            .filterNot { it.packageName == info.`package` && it.shortcutId == info.id } +
            PinnedRecord(info.`package`, info.id, label)
        val array = JSONArray()
        records.forEach {
            array.put(JSONObject().put("package", it.packageName).put("id", it.shortcutId).put("label", it.label))
        }
        prefs(context).edit().putString(KEY_PINNED, array.toString()).apply()
    }

    fun recordLegacy(context: Context, name: String, intent: Intent) {
        val uri = intent.toUri(Intent.URI_INTENT_SCHEME)
        val records = legacyRecords(context).filterNot { it.name == name } + LegacyRecord(name, uri)
        val array = JSONArray()
        records.forEach { array.put(JSONObject().put("name", it.name).put("intentUri", it.intentUri)) }
        prefs(context).edit().putString(KEY_LEGACY, array.toString()).apply()
    }

    fun pinnedRecords(context: Context): List<PinnedRecord> {
        val raw = prefs(context).getString(KEY_PINNED, null) ?: return emptyList()
        return runCatching {
            val array = JSONArray(raw)
            List(array.length()) { i ->
                val o = array.getJSONObject(i)
                PinnedRecord(o.getString("package"), o.getString("id"), o.optString("label", o.getString("id")))
            }
        }.getOrDefault(emptyList())
    }

    fun legacyRecords(context: Context): List<LegacyRecord> {
        val raw = prefs(context).getString(KEY_LEGACY, null) ?: return emptyList()
        return runCatching {
            val array = JSONArray(raw)
            List(array.length()) { i ->
                val o = array.getJSONObject(i)
                LegacyRecord(o.getString("name"), o.getString("intentUri"))
            }
        }.getOrDefault(emptyList())
    }

    /**
     * Resolve recorded pinned shortcuts to live ShortcutInfo + icon via
     * LauncherApps. Requires shortcut-host permission, which Android
     * grants to the default launcher; returns empty when Boner is not
     * the default HOME app.
     */
    fun resolvePinned(context: Context): List<Pair<PinnedRecord, Drawable?>> {
        val launcherApps = context.getSystemService(LauncherApps::class.java) ?: return emptyList()
        if (!launcherApps.hasShortcutHostPermission()) return emptyList()
        val density = context.resources.displayMetrics.densityDpi
        return pinnedRecords(context).mapNotNull { record ->
            val query = LauncherApps.ShortcutQuery()
                .setPackage(record.packageName)
                .setShortcutIds(listOf(record.shortcutId))
                .setQueryFlags(
                    LauncherApps.ShortcutQuery.FLAG_MATCH_PINNED or
                        LauncherApps.ShortcutQuery.FLAG_MATCH_DYNAMIC or
                        LauncherApps.ShortcutQuery.FLAG_MATCH_MANIFEST,
                )
            val info = runCatching {
                launcherApps.getShortcuts(query, Process.myUserHandle())?.firstOrNull()
            }.getOrNull() ?: return@mapNotNull null
            val icon = runCatching { launcherApps.getShortcutIconDrawable(info, density) }.getOrNull()
            record to icon
        }
    }

    fun launchPinned(context: Context, packageName: String, shortcutId: String): Boolean {
        val launcherApps = context.getSystemService(LauncherApps::class.java) ?: return false
        return runCatching {
            launcherApps.startShortcut(packageName, shortcutId, null, null, Process.myUserHandle())
            true
        }.getOrDefault(false)
    }

    fun launchLegacy(context: Context, name: String): Boolean {
        val record = legacyRecords(context).firstOrNull { it.name == name } ?: return false
        return runCatching {
            val intent = Intent.parseUri(record.intentUri, Intent.URI_INTENT_SCHEME)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            context.startActivity(intent)
            true
        }.getOrDefault(false)
    }

    private fun prefs(context: Context) =
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
}

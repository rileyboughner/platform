package dev.rileyboughner.launcher.shortcuts

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.widget.Toast

/**
 * Legacy pre-Oreo shortcut intake: com.android.launcher.action
 * .INSTALL_SHORTCUT, still used by ShortcutManagerCompat's fallback
 * path on old Android versions. Modern Chrome uses
 * [PinShortcutActivity] instead; this receiver just keeps the legacy
 * path working. Extras: "android.intent.extra.shortcut.NAME" and
 * "android.intent.extra.shortcut.INTENT".
 */
class InstallShortcutReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != "com.android.launcher.action.INSTALL_SHORTCUT") return
        val name = intent.getStringExtra(Intent.EXTRA_SHORTCUT_NAME) ?: return
        @Suppress("DEPRECATION")
        val shortcutIntent = intent.getParcelableExtra<Intent>(Intent.EXTRA_SHORTCUT_INTENT) ?: return
        PinnedShortcuts.recordLegacy(context, name, shortcutIntent)
        Toast.makeText(context, "Added $name", Toast.LENGTH_SHORT).show()
    }
}

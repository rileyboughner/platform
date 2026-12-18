package dev.rileyboughner.launcher.shortcuts

import android.app.Activity
import android.app.AlertDialog
import android.content.pm.LauncherApps
import android.os.Bundle
import android.widget.Toast

/**
 * Confirmation UI for LauncherApps.ACTION_CONFIRM_PIN_SHORTCUT — the
 * intent Android sends the *default launcher* when an app calls
 * ShortcutManager.requestPinShortcut (this is what Chrome's
 * "Install / Add to Home screen" uses for PWAs). Declaring this
 * activity is also what makes
 * ShortcutManager.isRequestPinShortcutSupported() return true, which
 * is the check Chrome uses before even showing the install menu item.
 */
class PinShortcutActivity : Activity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val launcherApps = getSystemService(LauncherApps::class.java)
        val request = launcherApps?.getPinItemRequest(intent)
        val info = request?.shortcutInfo
        if (request == null || info == null ||
            request.requestType != LauncherApps.PinItemRequest.REQUEST_TYPE_SHORTCUT ||
            !request.isValid
        ) {
            finish()
            return
        }

        val label = (info.shortLabel ?: info.longLabel ?: info.id).toString()
        val icon = runCatching {
            launcherApps.getShortcutIconDrawable(info, resources.displayMetrics.densityDpi)
        }.getOrNull()

        AlertDialog.Builder(this)
            .setTitle("Add to home screen?")
            .setMessage(label)
            .setIcon(icon)
            .setPositiveButton("Add") { _, _ ->
                // Record first so the shortcut shows in the app list even
                // if accept() races the next list query.
                PinnedShortcuts.recordPinned(this, info)
                val accepted = runCatching { request.accept() }.getOrDefault(false)
                Toast.makeText(
                    this,
                    if (accepted) "Added $label" else "Couldn't add $label",
                    Toast.LENGTH_SHORT,
                ).show()
                finish()
            }
            .setNegativeButton("Cancel") { _, _ -> finish() }
            .setOnCancelListener { finish() }
            .show()
    }
}

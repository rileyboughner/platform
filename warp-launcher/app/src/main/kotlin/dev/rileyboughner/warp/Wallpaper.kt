package dev.rileyboughner.warp

import android.app.WallpaperManager
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.Log
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

/**
 * Wallpaper from Riley's computers via the theme-sync hub on the
 * server (dotfiles scripts/theme-sync): desktop/laptop push their
 * active wallpaper there, Warp pulls it down. Unified mode reads the
 * shared state; split mode reads the workstation group, since Riley
 * asked for the computer wallpaper on the phone. Polls with the
 * 60s theme loop; cached file shows instantly and offline.
 */
object WallpaperSync {
    private val HUBS = listOf(
        "http://192.168.1.2:8765",
        "http://100.124.77.118:8765",
        "http://server.taila93a39.ts.net:8765",
    )

    private val http = OkHttpClient.Builder()
        .connectTimeout(4, TimeUnit.SECONDS)
        .readTimeout(20, TimeUnit.SECONDS)
        .build()

    private fun file(ctx: Context) = File(ctx.filesDir, "wallpaper.img")

    fun cached(ctx: Context): ImageBitmap? =
        decode(file(ctx))?.asImageBitmap()

    private fun decode(f: File): Bitmap? {
        if (!f.exists() || f.length() == 0L) return null
        return try {
            val bounds = BitmapFactory.Options().apply {
                inJustDecodeBounds = true
            }
            BitmapFactory.decodeFile(f.absolutePath, bounds)
            var sample = 1
            while (bounds.outWidth / sample > 1600 ||
                bounds.outHeight / sample > 1600
            ) {
                sample *= 2
            }
            BitmapFactory.decodeFile(
                f.absolutePath,
                BitmapFactory.Options().apply { inSampleSize = sample },
            )
        } catch (e: Exception) {
            Log.e("Warp", "wallpaper decode failed", e)
            null
        }
    }

    private fun getText(url: String): String? {
        val req = Request.Builder().url(url).build()
        http.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) return null
            return resp.body?.string()
        }
    }

    private fun getBytes(url: String): ByteArray? {
        val req = Request.Builder().url(url).build()
        http.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) return null
            return resp.body?.bytes()
        }
    }

    suspend fun sync(ctx: Context): ImageBitmap? =
        withContext(Dispatchers.IO) {
            val prefs = ctx.getSharedPreferences("warp", Context.MODE_PRIVATE)
            val cachedSha = prefs.getString("wallpaper_sha", null)
            for (hub in HUBS) {
                try {
                    val mode = JSONObject(getText("$hub/mode") ?: continue)
                        .optString("mode", "unified")
                    val path = if (mode == "split") {
                        "/state/workstation"
                    } else {
                        "/state"
                    }
                    val state = JSONObject(getText(hub + path) ?: continue)
                    val sha = state.optString("wallpaper_sha256")
                    if (sha.isBlank()) return@withContext cached(ctx)
                    if (sha == cachedSha && file(ctx).exists()) {
                        return@withContext cached(ctx)
                    }
                    val bytes = getBytes("$hub/wallpaper/$sha") ?: continue
                    val digest = MessageDigest.getInstance("SHA-256")
                        .digest(bytes)
                        .joinToString("") { "%02x".format(it) }
                    if (digest != sha) {
                        Log.e("Warp", "wallpaper hash mismatch from $hub")
                        continue
                    }
                    file(ctx).writeBytes(bytes)
                    prefs.edit()
                        .putString("wallpaper_sha", sha)
                        .putString(
                            "wallpaper_name",
                            state.optString("wallpaper"),
                        )
                        .apply()
                    val bitmap = decode(file(ctx))
                    if (bitmap != null) {
                        try {
                            WallpaperManager.getInstance(ctx).setBitmap(
                                bitmap, null, true,
                                WallpaperManager.FLAG_SYSTEM,
                            )
                        } catch (e: Exception) {
                            Log.e("Warp", "set system wallpaper failed", e)
                        }
                    }
                    Log.i(
                        "Warp",
                        "wallpaper synced: " +
                            state.optString("wallpaper") +
                            " from " + state.optString("writer"),
                    )
                    return@withContext bitmap?.asImageBitmap()
                        ?: cached(ctx)
                } catch (e: Exception) {
                    Log.e("Warp", "wallpaper sync via $hub failed", e)
                }
            }
            cached(ctx)
        }
}

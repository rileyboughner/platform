package dev.rileyboughner.warp

import android.content.Context
import android.webkit.CookieManager
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.withContext
import okhttp3.FormBody
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/**
 * Phone SSO: Riley signs in once in Warp with fleet credentials.
 * Warp logs into every fleet app with them (password used transiently,
 * never stored), seeds each app's session cookie into the WebView
 * cookie store, and keeps Weave/Reel session tokens in prefs for
 * universal search + localStorage seeding. Sessions are the apps'
 * own revocable sessions; sign-out clears cookies and tokens.
 */
object Sso {
    private val http = OkHttpClient.Builder()
        .connectTimeout(6, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .followRedirects(false)
        .build()

    // Cookie-session apps: POST /api/login {username,password}
    private val cookieApps = listOf(
        "Loom" to "https://loom.rileyboughner.dev",
        "Calendar" to "https://calendar.rileyboughner.dev",
        "Tasks" to "https://tasks.rileyboughner.dev",
        "Inbox" to "https://inbox.rileyboughner.dev",
        "Photos" to "https://photos.rileyboughner.dev",
        "Recipes" to "https://recipes.rileyboughner.dev",
        "Forge" to "https://forge.rileyboughner.dev",
        "Goals" to "https://goals.rileyboughner.dev",
    )

    // Token-session apps: POST /api/auth/login -> {token}
    private val tokenApps = listOf(
        Triple("Weave", "https://weave.rileyboughner.dev", "weave_token"),
        Triple("Reel", "https://reel.rileyboughner.dev", "reel_token"),
    )

    private fun seedCookies(url: String, setCookies: List<String>) {
        val cm = CookieManager.getInstance()
        setCookies.forEach { cm.setCookie(url, it) }
        cm.flush()
    }

    private fun loginCookieApp(
        origin: String, username: String, password: String,
    ): Boolean {
        val body = JSONObject()
            .put("username", username).put("password", password).toString()
        val req = Request.Builder().url("$origin/api/login")
            .post(body.toRequestBody("application/json".toMediaType()))
            .build()
        return try {
            http.newCall(req).execute().use { resp ->
                val cookies = resp.headers("Set-Cookie")
                if (resp.isSuccessful && cookies.isNotEmpty()) {
                    seedCookies(origin, cookies)
                    true
                } else false
            }
        } catch (e: Exception) {
            false
        }
    }

    private fun loginPlatform(username: String, password: String): Boolean {
        val origin = "https://dashboard.rileyboughner.dev"
        val form = FormBody.Builder()
            .add("username", username).add("password", password).build()
        val req = Request.Builder().url("$origin/login").post(form).build()
        return try {
            http.newCall(req).execute().use { resp ->
                val cookies = resp.headers("Set-Cookie")
                if ((resp.code == 302 || resp.isSuccessful) &&
                    cookies.isNotEmpty()
                ) {
                    seedCookies(origin, cookies)
                    true
                } else false
            }
        } catch (e: Exception) {
            false
        }
    }

    private fun loginTokenApp(
        origin: String, username: String, password: String,
    ): String? {
        val body = JSONObject()
            .put("username", username).put("password", password).toString()
        val req = Request.Builder().url("$origin/api/auth/login")
            .post(body.toRequestBody("application/json".toMediaType()))
            .build()
        return try {
            http.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) return null
                val json = JSONObject(resp.body?.string() ?: return null)
                json.optString("token").takeIf { it.isNotBlank() }
            }
        } catch (e: Exception) {
            null
        }
    }

    /** Returns per-app success. Password is never persisted. */
    suspend fun signIn(
        ctx: Context, username: String, password: String,
    ): Map<String, Boolean> = withContext(Dispatchers.IO) {
        coroutineScope {
            val jobs = cookieApps.map { (name, origin) ->
                async { name to loginCookieApp(origin, username, password) }
            } + async {
                "Platform" to loginPlatform(username, password)
            } + tokenApps.map { (name, origin, prefKey) ->
                async {
                    val token = loginTokenApp(origin, username, password)
                    if (token != null) {
                        ctx.getSharedPreferences("warp", Context.MODE_PRIVATE)
                            .edit().putString(prefKey, token).apply()
                    }
                    name to (token != null)
                }
            }
            val results = jobs.map { it.await() }.toMap()
            if (results.values.any { it }) {
                ctx.getSharedPreferences("warp", Context.MODE_PRIVATE)
                    .edit().putString("sso_user", username).apply()
            }
            results
        }
    }

    fun signedInUser(ctx: Context): String? =
        ctx.getSharedPreferences("warp", Context.MODE_PRIVATE)
            .getString("sso_user", null)

    fun signOut(ctx: Context) {
        CookieManager.getInstance().removeAllCookies(null)
        CookieManager.getInstance().flush()
        ctx.getSharedPreferences("warp", Context.MODE_PRIVATE).edit()
            .remove("sso_user").remove("weave_token")
            .remove("reel_token").apply()
    }

    /** JS to seed Weave/Reel localStorage token in a WebView, if any. */
    fun tokenSeedScript(ctx: Context, url: String): String? {
        val prefs = ctx.getSharedPreferences("warp", Context.MODE_PRIVATE)
        val (key, token) = when {
            url.startsWith("https://weave.") ->
                "weave.token" to prefs.getString("weave_token", null)
            url.startsWith("https://reel.") ->
                "reel.token" to prefs.getString("reel_token", null)
            else -> return null
        }
        token ?: return null
        val safe = token.replace("\\", "\\\\").replace("'", "\\'")
        return "if(localStorage.getItem('$key')!=='$safe'){" +
            "localStorage.setItem('$key','$safe');location.reload();}"
    }
}

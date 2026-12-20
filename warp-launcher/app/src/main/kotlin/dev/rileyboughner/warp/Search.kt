package dev.rileyboughner.warp

import android.webkit.CookieManager
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

/** One universal-search hit. Tap opens [url] in Warp's web overlay. */
data class Hit(
    val group: String,
    val title: String,
    val subtitle: String? = null,
    val url: String,
)

data class SearchOutcome(
    val hits: List<Hit> = emptyList(),
    /** Origins that returned 401/403: Riley signs in once via overlay. */
    val needsLogin: List<Pair<String, String>> = emptyList(),
    val loading: Boolean = false,
)

private const val LOOM = "https://calendar.rileyboughner.dev"
private const val WEAVE = "https://weave.rileyboughner.dev"
private const val REEL = "https://reel.rileyboughner.dev"
private const val RECIPES = "https://recipes.rileyboughner.dev"
private const val PHOTOS = "https://photos.rileyboughner.dev"

object UniversalSearch {
    @Volatile var weaveToken: String? = null
    @Volatile var reelToken: String? = null

    private val http = OkHttpClient.Builder()
        .connectTimeout(6, TimeUnit.SECONDS)
        .readTimeout(20, TimeUnit.SECONDS)
        .build()

    private fun enc(q: String) = URLEncoder.encode(q, "UTF-8")

    /** GET JSON with the WebView session cookie for that origin. */
    private fun getJson(url: String): Pair<Int, JSONObject?> {
        val builder = Request.Builder().url(url)
        CookieManager.getInstance().getCookie(url)?.let {
            builder.header("Cookie", it)
        }
        val token = when {
            url.startsWith(WEAVE) -> weaveToken
            url.startsWith(REEL) -> reelToken
            else -> null
        }
        token?.let { builder.header("Authorization", "Bearer $it") }
        return try {
            http.newCall(builder.build()).execute().use { resp ->
                val body = resp.body?.string()
                resp.code to body?.let {
                    try { JSONObject(it) } catch (e: Exception) { null }
                }
            }
        } catch (e: Exception) {
            0 to null
        }
    }

    private fun postJson(url: String, json: String): Pair<Int, JSONObject?> {
        val builder = Request.Builder().url(url)
            .post(json.toRequestBody("application/json".toMediaType()))
        CookieManager.getInstance().getCookie(url)?.let {
            builder.header("Cookie", it)
        }
        return try {
            http.newCall(builder.build()).execute().use { resp ->
                val body = resp.body?.string()
                resp.code to body?.let {
                    try { JSONObject(it) } catch (e: Exception) { null }
                }
            }
        } catch (e: Exception) {
            0 to null
        }
    }

    private fun JSONArray?.objs(): List<JSONObject> {
        if (this == null) return emptyList()
        return (0 until length()).mapNotNull { optJSONObject(it) }
    }

    private fun JSONObject.str(key: String): String? =
        optString(key).takeIf { it.isNotBlank() && it != "null" }

    private class Partial(
        val hits: List<Hit> = emptyList(),
        val login: Pair<String, String>? = null,
    )

    private fun loom(q: String): Partial {
        val (code, json) = getJson("$LOOM/api/search?q=${enc(q)}")
        if (code == 401 || code == 403) {
            return Partial(login = "Loom" to "https://loom.rileyboughner.dev")
        }
        json ?: return Partial()
        val hits = ArrayList<Hit>()
        json.optJSONArray("events").objs().take(6).forEach {
            hits.add(Hit("Calendar events", it.str("title") ?: return@forEach,
                it.str("start")?.take(16)?.replace("T", " "),
                "https://calendar.rileyboughner.dev"))
        }
        json.optJSONArray("tasks").objs().take(6).forEach {
            hits.add(Hit("Tasks", it.str("title") ?: return@forEach,
                if (it.optBoolean("done")) "done" else it.str("due")?.take(10),
                "https://tasks.rileyboughner.dev"))
        }
        json.optJSONArray("contacts").objs().take(6).forEach {
            hits.add(Hit("Contacts",
                it.str("fn") ?: it.str("name") ?: return@forEach,
                it.optJSONArray("emails")?.optJSONObject(0)?.str("value")
                    ?: it.str("org"),
                "https://loom.rileyboughner.dev/#contacts"))
        }
        json.optJSONArray("files").objs().take(8).forEach {
            hits.add(Hit("Files", it.str("name") ?: return@forEach,
                it.str("path"),
                "https://loom.rileyboughner.dev/#files"))
        }
        return Partial(hits)
    }

    private fun weaveMusic(q: String): Partial {
        val (code, json) = getJson("$WEAVE/api/search?q=${enc(q)}")
        if (code == 401 || code == 403) return Partial(login = "Weave" to WEAVE)
        json ?: return Partial()
        val hits = json.optJSONArray("results").objs().take(8).mapNotNull {
            Hit("Music", it.str("title") ?: return@mapNotNull null,
                it.str("artist_name"), WEAVE)
        }
        return Partial(hits)
    }

    private fun weaveBooks(q: String, kind: String, group: String): Partial {
        val (code, json) = getJson("$WEAVE/api/books/library?kind=$kind")
        if (code == 401 || code == 403) return Partial(login = "Weave" to WEAVE)
        json ?: return Partial()
        val needle = q.lowercase()
        val items = json.optJSONArray("items").objs()
            .ifEmpty { json.optJSONArray("library").objs() }
        val hits = items.filter {
            (it.str("title") ?: "").lowercase().contains(needle) ||
                (it.str("author") ?: "").lowercase().contains(needle)
        }.take(6).mapNotNull {
            Hit(group, it.str("title") ?: return@mapNotNull null,
                it.str("author"), WEAVE)
        }
        return Partial(hits)
    }

    private fun reel(q: String): Partial {
        val (code, json) = getJson("$REEL/api/search?q=${enc(q)}")
        if (code == 401 || code == 403) return Partial(login = "Reel" to REEL)
        json ?: return Partial()
        val hits = ArrayList<Hit>()
        json.optJSONArray("movies").objs().take(6).forEach {
            hits.add(Hit("Movies", it.str("title") ?: return@forEach,
                it.optInt("year").takeIf { y -> y > 0 }?.toString(), REEL))
        }
        json.optJSONArray("shows").objs().take(6).forEach {
            hits.add(Hit("Shows", it.str("title") ?: return@forEach, null, REEL))
        }
        return Partial(hits)
    }

    private fun recipes(q: String): Partial {
        val (code, json) = getJson("$RECIPES/api/recipes?q=${enc(q)}")
        if (code == 401 || code == 403) return Partial(login = "Recipes" to RECIPES)
        json ?: return Partial()
        val hits = json.optJSONArray("recipes").objs().take(6).mapNotNull {
            Hit("Recipes", it.str("title") ?: return@mapNotNull null,
                it.str("description"), RECIPES)
        }
        return Partial(hits)
    }

    private fun photos(q: String): Partial {
        val body = JSONObject().put("query", q).put("page", 1).toString()
        val (code, json) = postJson("$PHOTOS/api/search", body)
        if (code == 401 || code == 403) return Partial(login = "Photos" to PHOTOS)
        json ?: return Partial()
        val hits = json.optJSONArray("items").objs().take(8).mapNotNull {
            val name = it.str("originalFileName") ?: return@mapNotNull null
            val where = listOfNotNull(it.str("city"), it.str("state"))
                .joinToString(", ").ifBlank { null }
            Hit("Photos", name,
                where ?: it.str("localDateTime")?.take(10), PHOTOS)
        }
        return Partial(hits)
    }

    suspend fun search(q: String): SearchOutcome = withContext(Dispatchers.IO) {
        coroutineScope {
            val parts = listOf(
                async { loom(q) },
                async { weaveMusic(q) },
                async { weaveBooks(q, "podcast", "Podcasts") },
                async { weaveBooks(q, "audiobook", "Audiobooks") },
                async { reel(q) },
                async { recipes(q) },
                async { photos(q) },
            ).map { it.await() }
            SearchOutcome(
                hits = parts.flatMap { it.hits },
                needsLogin = parts.mapNotNull { it.login }.distinctBy { it.first },
            )
        }
    }
}

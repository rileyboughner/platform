package dev.rileyboughner.warp

import android.util.Log
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/** Custom fleet HA frontend data layer (HA REST API, long-lived token
 *  baked at build time like the Loom app password; never printed). */
data class HaEntity(
    val id: String,
    val state: String,
    val name: String,
    val attrs: JSONObject,
)

object Ha {
    @Volatile var lastError: String? = null

    private fun noteError(detail: String, e: Exception? = null) {
        lastError = detail
        if (e != null) Log.e("Warp", "HA: $detail", e)
        else Log.e("Warp", "HA: $detail")
    }

    private const val BASE = "https://home.rileyboughner.dev"
    private val http = OkHttpClient.Builder()
        .connectTimeout(6, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .build()

    private fun req(url: String): Request.Builder =
        Request.Builder().url(url)
            .header("Authorization", "Bearer ${BuildConfig.HA_TOKEN}")

    suspend fun states(): Map<String, HaEntity> = withContext(Dispatchers.IO) {
        if (BuildConfig.HA_TOKEN.isEmpty()) {
            noteError("no HA token baked into APK")
            return@withContext emptyMap()
        }
        try {
            http.newCall(req("$BASE/api/states").build()).execute().use { resp ->
                if (!resp.isSuccessful) {
                    noteError("HTTP ${resp.code} ${resp.message} /api/states")
                    return@withContext emptyMap()
                }
                lastError = null
                val arr = JSONArray(resp.body?.string() ?: "[]")
                val out = HashMap<String, HaEntity>()
                for (i in 0 until arr.length()) {
                    val o = arr.optJSONObject(i) ?: continue
                    val id = o.optString("entity_id")
                    val attrs = o.optJSONObject("attributes") ?: JSONObject()
                    out[id] = HaEntity(
                        id = id,
                        state = o.optString("state"),
                        name = attrs.optString("friendly_name", id),
                        attrs = attrs,
                    )
                }
                Log.i("Warp", "HA states ok, ${out.size} entities")
                out
            }
        } catch (e: Exception) {
            noteError("${e.javaClass.simpleName}: ${e.message}", e)
            emptyMap()
        }
    }

    /** Call a service, then re-read the entity to verify the result. */
    suspend fun call(
        domain: String, service: String, data: JSONObject,
        verifyId: String,
    ): HaEntity? = withContext(Dispatchers.IO) {
        try {
            val body = data.toString()
                .toRequestBody("application/json".toMediaType())
            http.newCall(
                req("$BASE/api/services/$domain/$service").post(body).build(),
            ).execute().use { resp ->
                if (!resp.isSuccessful) {
                    noteError(
                        "service $domain/$service HTTP ${resp.code}",
                    )
                    return@withContext null
                }
            }
            kotlinx.coroutines.delay(600)
            states()[verifyId]
        } catch (e: Exception) {
            noteError(
                "service $domain/$service " +
                    "${e.javaClass.simpleName}: ${e.message}", e,
            )
            null
        }
    }

    suspend fun toggle(entity: HaEntity): HaEntity? {
        val domain = entity.id.substringBefore('.')
        val service = when {
            entity.state == "on" -> "turn_off"
            entity.state == "off" -> "turn_on"
            else -> return null // unavailable: expected for bedroom light
        }
        return call(domain, service,
            JSONObject().put("entity_id", entity.id), entity.id)
    }

    suspend fun setBrightness(entity: HaEntity, pct: Int): HaEntity? =
        call("light", "turn_on",
            JSONObject().put("entity_id", entity.id)
                .put("brightness_pct", pct), entity.id)

    suspend fun setTemp(temp: Int): HaEntity? =
        call("climate", "set_temperature",
            JSONObject().put("entity_id", "climate.bedroom_thermostat")
                .put("temperature", temp), "climate.bedroom_thermostat")

    suspend fun scene(entity: HaEntity): HaEntity? =
        call("scene", "turn_on",
            JSONObject().put("entity_id", entity.id), entity.id)

    suspend fun tvPower(on: Boolean): HaEntity? =
        call("media_player", if (on) "turn_on" else "turn_off",
            JSONObject().put(
                "entity_id", "media_player.75_mini_led_un75m70hbfxza",
            ), "media_player.75_mini_led_un75m70hbfxza")
}

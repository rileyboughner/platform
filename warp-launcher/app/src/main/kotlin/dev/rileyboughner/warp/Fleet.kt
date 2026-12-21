package dev.rileyboughner.warp

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.Canvas
import android.util.Log
import android.util.Base64
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.util.concurrent.TimeUnit

/** Fleet design tokens, live from Platform settings. */
data class FleetTheme(
    val accent: Color = Color(0xFFE6E6E6),
    val glass: Float = 0.13f,
    val radius: Int = 4,
)

data class AppEntry(
    val label: String,
    val packageName: String,
    val icon: ImageBitmap?,
)

data class Glance(
    val nextEventTitle: String? = null,
    val nextEventWhen: String? = null,
    val openTasks: Int = 0,
    val topTasks: List<String> = emptyList(),
    val loaded: Boolean = false,
)

data class FleetApp(val name: String, val url: String)

val FLEET_APPS = listOf(
    FleetApp("Calendar", "https://calendar.rileyboughner.dev"),
    FleetApp("Tasks", "https://tasks.rileyboughner.dev"),
    FleetApp("Inbox", "https://inbox.rileyboughner.dev"),
    FleetApp("Loom", "https://loom.rileyboughner.dev"),
    FleetApp("Weave", "https://weave.rileyboughner.dev"),
    FleetApp("Reel", "https://reel.rileyboughner.dev"),
    FleetApp("Photos", "https://photos.rileyboughner.dev"),
    FleetApp("Forge", "https://forge.rileyboughner.dev"),
    FleetApp("Recipes", "https://recipes.rileyboughner.dev"),
    FleetApp("Goals", "https://goals.rileyboughner.dev"),
    FleetApp("Platform", "https://dashboard.rileyboughner.dev"),
)

object Fleet {
    /** Last DAV failure, surfaced in unreachable UI + logcat tag Warp. */
    @Volatile var lastError: String? = null

    fun noteError(where: String, detail: String, e: Exception? = null) {
        val msg = "$where: $detail"
        lastError = msg
        if (e != null) Log.e("Warp", msg, e) else Log.e("Warp", msg)
    }

    private val http = OkHttpClient.Builder()
        .connectTimeout(6, TimeUnit.SECONDS)
        .readTimeout(10, TimeUnit.SECONDS)
        .build()

    private const val LOOM = "https://loom.rileyboughner.dev"
    private const val USER = "rileyboughner"

    // ---------- Platform settings (accent / glass / radius) ----------

    suspend fun fetchTheme(ctx: Context): FleetTheme = withContext(Dispatchers.IO) {
        val prefs = ctx.getSharedPreferences("warp", Context.MODE_PRIVATE)
        val cached = FleetTheme(
            accent = Color(prefs.getInt("accent", 0xFFE6E6E6.toInt())),
            glass = prefs.getFloat("glass", 0.13f),
            radius = prefs.getInt("radius", 4),
        )
        try {
            val req = Request.Builder()
                .url("$LOOM/api/platform-settings")
                .build()
            http.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) return@withContext cached
                val body = resp.body?.string() ?: return@withContext cached
                val settings = JSONObject(body).optJSONObject("settings")
                    ?: return@withContext cached
                val accentHex = settings.optString("accent", "#e6e6e6")
                val accentInt = android.graphics.Color.parseColor(accentHex)
                val theme = FleetTheme(
                    accent = Color(accentInt),
                    glass = settings.optDouble("glass", 0.13).toFloat(),
                    radius = settings.optInt("radius", 4),
                )
                prefs.edit()
                    .putInt("accent", accentInt)
                    .putFloat("glass", theme.glass)
                    .putInt("radius", theme.radius)
                    .apply()
                theme
            }
        } catch (e: Exception) {
            Log.e("Warp", "theme fetch failed", e)
            cached
        }
    }

    // ---------- Installed apps ----------

    suspend fun loadApps(ctx: Context): List<AppEntry> = withContext(Dispatchers.IO) {
        val pm = ctx.packageManager
        val intent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        val resolved = pm.queryIntentActivities(intent, PackageManager.MATCH_ALL)
        val seen = HashSet<String>()
        val apps = ArrayList<AppEntry>()
        for (ri in resolved) {
            val pkg = ri.activityInfo.packageName
            if (pkg == ctx.packageName) continue
            if (!seen.add(pkg)) continue
            val label = ri.loadLabel(pm).toString()
            val icon = try {
                val d = ri.loadIcon(pm)
                val bmp = Bitmap.createBitmap(144, 144, Bitmap.Config.ARGB_8888)
                val canvas = Canvas(bmp)
                d.setBounds(0, 0, 144, 144)
                d.draw(canvas)
                bmp.asImageBitmap()
            } catch (e: Exception) {
                null
            }
            apps.add(AppEntry(label, pkg, icon))
        }
        apps.sortedBy { it.label.lowercase() }
    }

    fun launchApp(ctx: Context, packageName: String): Boolean {
        val intent = ctx.packageManager.getLaunchIntentForPackage(packageName)
            ?: return false
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        ctx.startActivity(intent)
        return true
    }

    /** Fleet app: installed PWA by label if present, else the web app. */
    fun launchFleet(ctx: Context, app: FleetApp, apps: List<AppEntry>) {
        val pwa = apps.firstOrNull {
            it.label.equals(app.name, ignoreCase = true) &&
                it.packageName.startsWith("org.chromium.webapk")
        }
        if (pwa != null && launchApp(ctx, pwa.packageName)) return
        val view = Intent(Intent.ACTION_VIEW, android.net.Uri.parse(app.url))
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        ctx.startActivity(view)
    }

    private val HOST_APP = mapOf(
        "calendar.rileyboughner.dev" to "Calendar",
        "tasks.rileyboughner.dev" to "Tasks",
        "inbox.rileyboughner.dev" to "Inbox",
        "loom.rileyboughner.dev" to "Loom",
        "weave.rileyboughner.dev" to "Weave",
        "reel.rileyboughner.dev" to "Reel",
        "photos.rileyboughner.dev" to "Photos",
        "forge.rileyboughner.dev" to "Forge",
        "recipes.rileyboughner.dev" to "Recipes",
        "goals.rileyboughner.dev" to "Goals",
        "dashboard.rileyboughner.dev" to "Platform",
    )

    /**
     * Open a fleet deep link in the app itself: the installed PWA
     * (by label) when present so the exact item opens in its own
     * window, else the default browser. Never a Warp wrapper.
     */
    fun openUrl(ctx: Context, url: String, apps: List<AppEntry>) {
        val uri = android.net.Uri.parse(url)
        val appName = HOST_APP[uri.host]
        val pwa = appName?.let { name ->
            apps.firstOrNull {
                it.label.equals(name, ignoreCase = true) &&
                    it.packageName.startsWith("org.chromium.webapk")
            }
        }
        if (pwa != null) {
            try {
                ctx.startActivity(
                    Intent(Intent.ACTION_VIEW, uri)
                        .setPackage(pwa.packageName)
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                )
                return
            } catch (e: Exception) {
                Log.e("Warp", "PWA deep link failed for $url", e)
            }
        }
        ctx.startActivity(
            Intent(Intent.ACTION_VIEW, uri)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
        )
    }

    fun looksLikeUrl(q: String): Boolean {
        if (q.contains(" ") || q.isBlank()) return false
        if (q.startsWith("http://") || q.startsWith("https://")) return true
        return Regex(
            "^[A-Za-z0-9-]+(\\.[A-Za-z0-9-]+)+([/?#].*)?$",
        ).matches(q)
    }

    /** Web search / URL in Vivaldi, its default search engine. */
    fun openWeb(ctx: Context, query: String) {
        val q = query.trim()
        if (q.isEmpty()) return
        val vivaldi = "com.vivaldi.browser"
        if (looksLikeUrl(q)) {
            val url = if (q.startsWith("http")) q else "https://$q"
            try {
                ctx.startActivity(
                    Intent(Intent.ACTION_VIEW, android.net.Uri.parse(url))
                        .setPackage(vivaldi)
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                )
                return
            } catch (e: Exception) {
                Log.e("Warp", "Vivaldi URL open failed", e)
            }
            ctx.startActivity(
                Intent(Intent.ACTION_VIEW, android.net.Uri.parse(url))
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            )
            return
        }
        try {
            ctx.startActivity(
                Intent(Intent.ACTION_WEB_SEARCH)
                    .setPackage(vivaldi)
                    .putExtra(android.app.SearchManager.QUERY, q)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            )
        } catch (e: Exception) {
            Log.e("Warp", "Vivaldi web search failed", e)
            ctx.startActivity(
                Intent(
                    Intent.ACTION_VIEW,
                    android.net.Uri.parse(
                        "https://duckduckgo.com/?q=" +
                            android.net.Uri.encode(q),
                    ),
                ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            )
        }
    }

    // ---------- Loom CalDAV glance ----------

    private fun dav(method: String, url: String, body: String): String? {
        val password = BuildConfig.LOOM_APP_PASSWORD
        if (password.isEmpty()) {
            noteError("DAV $method", "no Loom app password baked into APK")
            return null
        }
        val creds = Base64.encodeToString(
            "$USER:$password".toByteArray(), Base64.NO_WRAP,
        )
        val req = Request.Builder()
            .url(url)
            .method(method, body.toRequestBody("application/xml; charset=utf-8".toMediaType()))
            .header("Authorization", "Basic $creds")
            .header("Depth", "1")
            .build()
        return try {
            http.newCall(req).execute().use { resp ->
                if (resp.isSuccessful) {
                    lastError = null
                    resp.body?.string()
                } else {
                    noteError(
                        "DAV $method",
                        "HTTP ${resp.code} ${resp.message} $url",
                    )
                    null
                }
            }
        } catch (e: Exception) {
            noteError(
                "DAV $method",
                "${e.javaClass.simpleName}: ${e.message} $url", e,
            )
            null
        }
    }

    private data class Collection(
        val href: String, val isTasks: Boolean, val name: String,
    )

    private fun collections(): List<Collection> {
        val body = """<?xml version="1.0" encoding="utf-8"?>
<D:propfind xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
  <D:prop><D:displayname/><D:resourcetype/><C:supported-calendar-component-set/></D:prop>
</D:propfind>"""
        val xml = dav("PROPFIND", "$LOOM/dav/calendars/$USER/", body)
            ?: return emptyList()
        Log.i("Warp", "DAV PROPFIND ok, ${xml.length} bytes")
        val out = ArrayList<Collection>()
        // Split per response; classify by component set.
        for (chunk in xml.split("<D:response>").drop(1)) {
            val href = Regex("<D:href>([^<]+)</D:href>").find(chunk)?.groupValues?.get(1)
                ?: continue
            if (!href.contains("/dav/calendars/")) continue
            val isTasks = chunk.contains("VTODO")
            val isEvents = chunk.contains("VEVENT")
            val name = Regex("<D:displayname>([^<]*)</D:displayname>")
                .find(chunk)?.groupValues?.get(1)?.trim()
                ?.takeIf { it.isNotBlank() }
                ?: href.trimEnd('/').substringAfterLast('/')
            if (isTasks || isEvents) out.add(Collection(href, isTasks, name))
        }
        return out
    }

    private data class DavItem(val href: String, val etag: String?, val ics: String)

    private fun reportItems(
        href: String, component: String, filter: String,
    ): List<DavItem> {
        val body = """<?xml version="1.0" encoding="utf-8"?>
<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
  <D:prop><D:getetag/><C:calendar-data/></D:prop>
  <C:filter><C:comp-filter name="VCALENDAR">
    <C:comp-filter name="$component">$filter</C:comp-filter>
  </C:comp-filter></C:filter>
</C:calendar-query>"""
        val url = if (href.startsWith("http")) href else LOOM + href
        val xml = dav("REPORT", url, body) ?: return emptyList()
        val out = ArrayList<DavItem>()
        for (chunk in xml.split("<D:response>").drop(1)) {
            val itemHref = Regex("<D:href>([^<]+)</D:href>")
                .find(chunk)?.groupValues?.get(1) ?: continue
            val ics = Regex(
                "<C:calendar-data[^>]*>(.*?)</C:calendar-data>",
                RegexOption.DOT_MATCHES_ALL,
            ).find(chunk)?.groupValues?.get(1)
                ?.replace("&lt;", "<")?.replace("&gt;", ">")
                ?.replace("&amp;", "&")?.trim() ?: continue
            val etag = Regex("<D:getetag>([^<]*)</D:getetag>")
                .find(chunk)?.groupValues?.get(1)?.trim()
            out.add(DavItem(itemHref, etag, ics))
        }
        return out
    }

    private fun davPut(url: String, ics: String, etag: String?): Boolean {
        val password = BuildConfig.LOOM_APP_PASSWORD
        if (password.isEmpty()) {
            noteError("DAV PUT", "no Loom app password baked into APK")
            return false
        }
        val creds = Base64.encodeToString(
            "$USER:$password".toByteArray(), Base64.NO_WRAP,
        )
        val builder = Request.Builder()
            .url(if (url.startsWith("http")) url else LOOM + url)
            .put(ics.toRequestBody("text/calendar; charset=utf-8".toMediaType()))
            .header("Authorization", "Basic $creds")
        if (!etag.isNullOrBlank()) builder.header("If-Match", etag)
        return try {
            http.newCall(builder.build()).execute().use { resp ->
                if (!resp.isSuccessful) {
                    noteError("DAV PUT", "HTTP ${resp.code} ${resp.message}")
                }
                resp.isSuccessful
            }
        } catch (e: Exception) {
            noteError(
                "DAV PUT",
                "${e.javaClass.simpleName}: ${e.message}", e,
            )
            false
        }
    }

    private fun report(href: String, component: String, filter: String): List<String> {
        val body = """<?xml version="1.0" encoding="utf-8"?>
<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
  <D:prop><C:calendar-data/></D:prop>
  <C:filter><C:comp-filter name="VCALENDAR">
    <C:comp-filter name="$component">$filter</C:comp-filter>
  </C:comp-filter></C:filter>
</C:calendar-query>"""
        val url = if (href.startsWith("http")) href else LOOM + href
        val xml = dav("REPORT", url, body) ?: return emptyList()
        return Regex(
            "<C:calendar-data[^>]*>(.*?)</C:calendar-data>",
            RegexOption.DOT_MATCHES_ALL,
        ).findAll(xml).map {
            it.groupValues[1]
                .replace("&lt;", "<").replace("&gt;", ">")
                .replace("&amp;", "&").trim()
        }.toList()
    }

    private fun field(ics: String, name: String): String? {
        // Unfold continuation lines, then find NAME[;params]:value
        val unfolded = ics.replace("\r\n ", "").replace("\n ", "")
        for (line in unfolded.lines()) {
            val colon = line.indexOf(':')
            if (colon < 0) continue
            val key = line.substring(0, colon).substringBefore(';')
            if (key.equals(name, ignoreCase = true)) {
                return line.substring(colon + 1).trim()
            }
        }
        return null
    }

    private fun parseIcsDate(value: String): Instant? {
        val v = value.trim()
        return try {
            when {
                v.endsWith("Z") && v.length >= 15 ->
                    LocalDateTime.parse(
                        v.dropLast(1),
                        DateTimeFormatter.ofPattern("yyyyMMdd'T'HHmmss"),
                    ).toInstant(ZoneOffset.UTC)
                v.contains("T") ->
                    LocalDateTime.parse(
                        v.take(15),
                        DateTimeFormatter.ofPattern("yyyyMMdd'T'HHmmss"),
                    ).atZone(ZoneId.systemDefault()).toInstant()
                v.length == 8 ->
                    LocalDate.parse(v, DateTimeFormatter.ofPattern("yyyyMMdd"))
                        .atStartOfDay(ZoneId.systemDefault()).toInstant()
                else -> null
            }
        } catch (e: Exception) {
            null
        }
    }


    private fun fields(ics: String, name: String): List<String> {
        val unfolded = ics.replace("\r\n ", "").replace("\n ", "")
        val out = ArrayList<String>()
        for (line in unfolded.lines()) {
            val colon = line.indexOf(':')
            if (colon < 0) continue
            val key = line.substring(0, colon).substringBefore(';')
            if (key.equals(name, ignoreCase = true)) {
                out.addAll(line.substring(colon + 1).split(',').map { it.trim() })
            }
        }
        return out
    }

    /** Next occurrence at/after [now] for simple RRULEs, EXDATE-aware. */
    private fun nextOccurrence(ics: String, start: Instant, now: Instant): Instant? {
        val rrule = field(ics, "RRULE") ?: return if (start.isAfter(now.minusSeconds(3600))) start else null
        val parts = rrule.split(';').mapNotNull {
            val kv = it.split('=', limit = 2)
            if (kv.size == 2) kv[0].uppercase() to kv[1].uppercase() else null
        }.toMap()
        val freq = parts["FREQ"] ?: return null
        val interval = parts["INTERVAL"]?.toIntOrNull() ?: 1
        val count = parts["COUNT"]?.toIntOrNull()
        val until = parts["UNTIL"]?.let { parseIcsDate(it) }
        val byDay = parts["BYDAY"]?.split(',')?.map { it.takeLast(2) }?.toSet()
        val exdates = fields(ics, "EXDATE").mapNotNull { parseIcsDate(it) }.toSet()
        val zone = ZoneId.systemDefault()
        val startDt = start.atZone(zone)
        val dayNames = listOf("MO", "TU", "WE", "TH", "FR", "SA", "SU")
        var seen = 0
        // Without COUNT we can jump straight to near today; interval
        // math is anchored on DTSTART so results are identical.
        var date = if (count == null) {
            maxOf(
                startDt.toLocalDate(),
                now.atZone(zone).toLocalDate().minusDays(8),
            )
        } else {
            startDt.toLocalDate()
        }
        val limit = now.atZone(zone).toLocalDate().plusDays(90)
        var guard = 0
        while (!date.isAfter(limit) && guard++ < 6000) {
            val matches = when (freq) {
                "DAILY" -> {
                    val days = java.time.temporal.ChronoUnit.DAYS.between(
                        startDt.toLocalDate(), date,
                    )
                    days % interval == 0L &&
                        (byDay == null || dayNames[date.dayOfWeek.value - 1] in byDay)
                }
                "WEEKLY" -> {
                    val weeks = java.time.temporal.ChronoUnit.WEEKS.between(
                        startDt.toLocalDate().with(java.time.DayOfWeek.MONDAY),
                        date.with(java.time.DayOfWeek.MONDAY),
                    )
                    weeks % interval == 0L &&
                        dayNames[date.dayOfWeek.value - 1] in
                        (byDay ?: setOf(dayNames[startDt.dayOfWeek.value - 1]))
                }
                "MONTHLY" -> {
                    val months = java.time.temporal.ChronoUnit.MONTHS.between(
                        startDt.toLocalDate().withDayOfMonth(1),
                        date.withDayOfMonth(1),
                    )
                    months % interval == 0L && date.dayOfMonth == startDt.dayOfMonth
                }
                "YEARLY" -> {
                    val years = (date.year - startDt.year).toLong()
                    years % interval == 0L &&
                        date.month == startDt.month &&
                        date.dayOfMonth == startDt.dayOfMonth
                }
                else -> false
            }
            if (matches && !date.isBefore(startDt.toLocalDate())) {
                val occ = date.atTime(startDt.toLocalTime()).atZone(zone).toInstant()
                if (until != null && occ.isAfter(until)) return null
                seen++
                if (count != null && seen > count) return null
                if (occ.isAfter(now.minusSeconds(3600)) && occ !in exdates) {
                    return occ
                }
            }
            date = date.plusDays(1)
        }
        return null
    }

    suspend fun fetchGlance(): Glance = withContext(Dispatchers.IO) {
        val cols = collections()
        if (cols.isEmpty()) return@withContext Glance(loaded = true)

        // Tasks: open VTODOs across all task categories.
        var open = 0
        val titles = ArrayList<Pair<String, Instant?>>()
        for (col in cols.filter { it.isTasks }) {
            for (ics in report(col.href, "VTODO", "")) {
                val status = field(ics, "STATUS")?.uppercase()
                if (status == "COMPLETED" || status == "CANCELLED") continue
                if (field(ics, "COMPLETED") != null) continue
                open++
                val summary = field(ics, "SUMMARY") ?: continue
                val due = field(ics, "DUE")?.let { parseIcsDate(it) }
                titles.add(summary to due)
            }
        }
        val top = titles
            .sortedWith(compareBy(nullsLast()) { it.second })
            .take(3).map { it.first }

        // Next event: soonest future DTSTART in the next 14 days.
        val now = Instant.now()
        val fmt = DateTimeFormatter.ofPattern("yyyyMMdd'T'HHmmss'Z'")
            .withZone(ZoneOffset.UTC)
        val range = """<C:time-range start="${fmt.format(now)}" end="${
            fmt.format(now.plusSeconds(14 * 24 * 3600))
        }"/>"""
        var bestTitle: String? = null
        var bestStart: Instant? = null
        for (col in cols.filter { !it.isTasks }) {
            for (ics in report(col.href, "VEVENT", range)) {
                val startRaw = field(ics, "DTSTART") ?: continue
                val dtstart = parseIcsDate(startRaw) ?: continue
                val start = nextOccurrence(ics, dtstart, now) ?: continue
                if (bestStart == null || start.isBefore(bestStart)) {
                    bestStart = start
                    bestTitle = field(ics, "SUMMARY")
                }
            }
        }
        val whenText = bestStart?.let {
            val zone = ZoneId.systemDefault()
            val dt = it.atZone(zone)
            val today = LocalDate.now(zone)
            val day = when (dt.toLocalDate()) {
                today -> "Today"
                today.plusDays(1) -> "Tomorrow"
                else -> dt.format(DateTimeFormatter.ofPattern("EEE MMM d"))
            }
            "$day ${dt.format(DateTimeFormatter.ofPattern("h:mm a"))}"
        }

        Glance(
            nextEventTitle = bestTitle,
            nextEventWhen = whenText,
            openTasks = open,
            topTasks = top,
            loaded = true,
        )
    }

    // ---------- Native Calendar / Todo pages (CalDAV) ----------
    // WebView embedding of calendar./tasks. painted chrome but never
    // the body on Riley's Pixel across two fix attempts; native pages
    // like the HA page are the seamless answer.

    data class WarpTask(
        val title: String,
        val due: Instant?,
        val priority: Int,
        val category: String,
        val href: String,
        val etag: String?,
        val ics: String,
    )

    data class WarpEvent(
        val title: String,
        val start: Instant,
        val end: Instant?,
        val allDay: Boolean,
        val category: String,
        val location: String?,
    )

    suspend fun fetchTasks(): List<WarpTask>? = withContext(Dispatchers.IO) {
        val cols = collections().filter { it.isTasks }
        if (cols.isEmpty()) return@withContext null
        val out = ArrayList<WarpTask>()
        for (col in cols) {
            for (item in reportItems(col.href, "VTODO", "")) {
                val status = field(item.ics, "STATUS")?.uppercase()
                if (status == "COMPLETED" || status == "CANCELLED") continue
                if (field(item.ics, "COMPLETED") != null) continue
                val title = field(item.ics, "SUMMARY") ?: continue
                out.add(
                    WarpTask(
                        title = title.replace("\\,", ",").replace("\\n", " "),
                        due = field(item.ics, "DUE")?.let { parseIcsDate(it) },
                        priority = field(item.ics, "PRIORITY")
                            ?.toIntOrNull() ?: 0,
                        category = col.name,
                        href = item.href,
                        etag = item.etag,
                        ics = item.ics,
                    ),
                )
            }
        }
        out.sortedWith(
            compareBy(nullsLast()) { it.due },
        )
    }

    suspend fun completeTask(task: WarpTask): Boolean =
        withContext(Dispatchers.IO) {
            val stamp = DateTimeFormatter.ofPattern("yyyyMMdd'T'HHmmss'Z'")
                .withZone(ZoneOffset.UTC).format(Instant.now())
            val kept = task.ics.lines().filter { line ->
                val key = line.substringBefore(':').substringBefore(';')
                    .uppercase()
                key !in setOf("STATUS", "COMPLETED", "PERCENT-COMPLETE")
            }
            val updated = kept.joinToString("\r\n").replace(
                "END:VTODO",
                "STATUS:COMPLETED\r\nCOMPLETED:$stamp\r\n" +
                    "PERCENT-COMPLETE:100\r\nEND:VTODO",
            )
            davPut(task.href, updated, task.etag)
        }

    suspend fun addTask(title: String): Boolean = withContext(Dispatchers.IO) {
        val cols = collections().filter { it.isTasks }
        val col = cols.firstOrNull { it.name.equals("Personal", true) }
            ?: cols.firstOrNull() ?: return@withContext false
        val uid = java.util.UUID.randomUUID().toString() + "@warp"
        val stamp = DateTimeFormatter.ofPattern("yyyyMMdd'T'HHmmss'Z'")
            .withZone(ZoneOffset.UTC).format(Instant.now())
        val summary = title.replace("\\", "\\\\").replace(",", "\\,")
            .replace(";", "\\;").replace("\n", "\\n")
        val ics = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" +
            "PRODID:-//Warp//EN\r\nBEGIN:VTODO\r\nUID:$uid\r\n" +
            "DTSTAMP:$stamp\r\nSUMMARY:$summary\r\n" +
            "STATUS:NEEDS-ACTION\r\nEND:VTODO\r\nEND:VCALENDAR\r\n"
        davPut(col.href.trimEnd('/') + "/$uid.ics", ics, null)
    }

    /** Event calendar names for the add-event picker. */
    suspend fun calendarNames(): List<String> = withContext(Dispatchers.IO) {
        collections().filter { !it.isTasks }.map { it.name }
            .distinct().sortedWith(
                compareBy({ !it.equals("Personal", true) }, { it }),
            )
    }

    private fun icsEscape(text: String): String = text
        .replace("\\", "\\\\").replace(",", "\\,")
        .replace(";", "\\;").replace("\n", "\\n")

    /**
     * Create an event via CalDAV PUT. [start]/[end] null = all-day.
     * Times are local wall-clock on [date].
     */
    suspend fun addEvent(
        title: String,
        calendarName: String?,
        date: LocalDate,
        start: java.time.LocalTime?,
        end: java.time.LocalTime?,
        location: String?,
    ): Boolean = withContext(Dispatchers.IO) {
        val cols = collections().filter { !it.isTasks }
        val col = cols.firstOrNull {
            it.name.equals(calendarName, true)
        } ?: cols.firstOrNull { it.name.equals("Personal", true) }
            ?: cols.firstOrNull() ?: return@withContext false
        val uid = java.util.UUID.randomUUID().toString() + "@warp"
        val stamp = DateTimeFormatter.ofPattern("yyyyMMdd'T'HHmmss'Z'")
            .withZone(ZoneOffset.UTC).format(Instant.now())
        val zone = ZoneId.systemDefault()
        val utcFmt = DateTimeFormatter.ofPattern("yyyyMMdd'T'HHmmss'Z'")
            .withZone(ZoneOffset.UTC)
        val dateFmt = DateTimeFormatter.ofPattern("yyyyMMdd")
        val dtLines = if (start == null) {
            "DTSTART;VALUE=DATE:${date.format(dateFmt)}\r\n" +
                "DTEND;VALUE=DATE:${date.plusDays(1).format(dateFmt)}\r\n"
        } else {
            val startInstant = date.atTime(start).atZone(zone).toInstant()
            val endInstant = date.atTime(end ?: start.plusHours(1))
                .atZone(zone).toInstant()
                .let {
                    if (it.isAfter(startInstant)) it
                    else startInstant.plusSeconds(3600)
                }
            "DTSTART:${utcFmt.format(startInstant)}\r\n" +
                "DTEND:${utcFmt.format(endInstant)}\r\n"
        }
        val ics = "BEGIN:VCALENDAR\r\nVERSION:2.0\r\n" +
            "PRODID:-//Warp//EN\r\nBEGIN:VEVENT\r\nUID:$uid\r\n" +
            "DTSTAMP:$stamp\r\n" + dtLines +
            "SUMMARY:${icsEscape(title)}\r\n" +
            (if (!location.isNullOrBlank()) {
                "LOCATION:${icsEscape(location)}\r\n"
            } else {
                ""
            }) +
            "END:VEVENT\r\nEND:VCALENDAR\r\n"
        davPut(col.href.trimEnd('/') + "/$uid.ics", ics, null)
    }

    /** All occurrences of an event inside [from, to], EXDATE-aware. */
    private fun occurrences(
        ics: String, start: Instant, from: Instant, to: Instant,
    ): List<Instant> {
        val rrule = field(ics, "RRULE")
            ?: return if (!start.isBefore(from) && start.isBefore(to)) {
                listOf(start)
            } else {
                emptyList()
            }
        val parts = rrule.split(';').mapNotNull {
            val kv = it.split('=', limit = 2)
            if (kv.size == 2) kv[0].uppercase() to kv[1].uppercase() else null
        }.toMap()
        val freq = parts["FREQ"] ?: return emptyList()
        val interval = parts["INTERVAL"]?.toIntOrNull() ?: 1
        val count = parts["COUNT"]?.toIntOrNull()
        val until = parts["UNTIL"]?.let { parseIcsDate(it) }
        val byDay = parts["BYDAY"]?.split(',')
            ?.map { it.takeLast(2) }?.toSet()
        val exdates = fields(ics, "EXDATE")
            .mapNotNull { parseIcsDate(it) }.toSet()
        val zone = ZoneId.systemDefault()
        val startDt = start.atZone(zone)
        val dayNames = listOf("MO", "TU", "WE", "TH", "FR", "SA", "SU")
        val out = ArrayList<Instant>()
        var seen = 0
        var date = if (count == null) {
            maxOf(
                startDt.toLocalDate(),
                from.atZone(zone).toLocalDate().minusDays(8),
            )
        } else {
            startDt.toLocalDate()
        }
        val limit = to.atZone(zone).toLocalDate().plusDays(1)
        var guard = 0
        while (!date.isAfter(limit) && guard++ < 6000) {
            val matches = when (freq) {
                "DAILY" -> {
                    val days = java.time.temporal.ChronoUnit.DAYS.between(
                        startDt.toLocalDate(), date,
                    )
                    days % interval == 0L &&
                        (byDay == null ||
                            dayNames[date.dayOfWeek.value - 1] in byDay)
                }
                "WEEKLY" -> {
                    val weeks = java.time.temporal.ChronoUnit.WEEKS.between(
                        startDt.toLocalDate().with(java.time.DayOfWeek.MONDAY),
                        date.with(java.time.DayOfWeek.MONDAY),
                    )
                    weeks % interval == 0L &&
                        dayNames[date.dayOfWeek.value - 1] in
                        (byDay ?: setOf(
                            dayNames[startDt.dayOfWeek.value - 1],
                        ))
                }
                "MONTHLY" -> {
                    val months = java.time.temporal.ChronoUnit.MONTHS.between(
                        startDt.toLocalDate().withDayOfMonth(1),
                        date.withDayOfMonth(1),
                    )
                    months % interval == 0L &&
                        date.dayOfMonth == startDt.dayOfMonth
                }
                "YEARLY" -> {
                    val years = (date.year - startDt.year).toLong()
                    years % interval == 0L &&
                        date.month == startDt.month &&
                        date.dayOfMonth == startDt.dayOfMonth
                }
                else -> false
            }
            if (matches && !date.isBefore(startDt.toLocalDate())) {
                val occ = date.atTime(startDt.toLocalTime())
                    .atZone(zone).toInstant()
                if (until != null && occ.isAfter(until)) break
                seen++
                if (count != null && seen > count) break
                if (!occ.isBefore(from) && occ.isBefore(to) &&
                    occ !in exdates
                ) {
                    out.add(occ)
                }
            }
            date = date.plusDays(1)
        }
        return out
    }

    suspend fun fetchEvents(days: Long = 60): List<WarpEvent>? =
        withContext(Dispatchers.IO) {
            val cols = collections().filter { !it.isTasks }
            if (cols.isEmpty()) return@withContext null
            val zone = ZoneId.systemDefault()
            val from = LocalDate.now(zone).atStartOfDay(zone).toInstant()
            val to = from.plusSeconds(days * 24 * 3600)
            val fmt = DateTimeFormatter.ofPattern("yyyyMMdd'T'HHmmss'Z'")
                .withZone(ZoneOffset.UTC)
            // Query a wider window so recurring series that started
            // long ago are returned, then expand locally.
            val range = """<C:time-range start="${
                fmt.format(from.minusSeconds(370L * 24 * 3600))
            }" end="${fmt.format(to)}"/>"""
            val out = ArrayList<WarpEvent>()
            for (col in cols) {
                for (ics in report(col.href, "VEVENT", range)) {
                    val startRaw = field(ics, "DTSTART") ?: continue
                    val dtstart = parseIcsDate(startRaw) ?: continue
                    val dtend = field(ics, "DTEND")?.let { parseIcsDate(it) }
                    val duration = if (dtend != null) {
                        dtend.epochSecond - dtstart.epochSecond
                    } else {
                        3600L
                    }
                    val title = field(ics, "SUMMARY") ?: "(no title)"
                    for (occ in occurrences(ics, dtstart, from, to)) {
                        out.add(
                            WarpEvent(
                                title = title.replace("\\,", ","),
                                start = occ,
                                end = occ.plusSeconds(duration),
                                allDay = !startRaw.contains("T"),
                                category = col.name,
                                location = field(ics, "LOCATION")
                                    ?.replace("\\,", ","),
                            ),
                        )
                    }
                }
            }
            out.sortedBy { it.start }
        }
}

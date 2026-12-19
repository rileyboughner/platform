package dev.rileyboughner.launcher.loom

import android.util.Base64
import android.util.Xml
import org.xmlpull.v1.XmlPullParser
import java.io.IOException
import java.io.StringReader
import java.util.concurrent.TimeUnit
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody

/**
 * Minimal CalDAV client for the Loom Tasks calendar — just enough for
 * the Todo page: a calendar-query REPORT that returns every VTODO's
 * calendar-data in one round trip, and a PUT to write a modified VTODO
 * back (completing a task). Blocking I/O — callers (see
 * [LoomTasksRepository]) run this on [kotlinx.coroutines.Dispatchers.IO].
 *
 * Credentials are only ever placed in the Authorization header, never
 * logged, and never included in any exception message thrown from here.
 */
internal object LoomCalDav {

    private const val BASE_URL = "https://loom.rileyboughner.dev"
    private const val TIMEOUT_MS = 10_000

    /**
     * Discovers the VTODO collection (task list) for [username] via
     * PROPFIND on the calendar home — Loom collections are
     * `/dav/calendars/<user>/tasks-<id>/`, so the href cannot be
     * hardcoded. Prefers the list named "Tasks", else the first VTODO
     * collection.
     */
    fun discoverTasksCollection(username: String, appPassword: String): String {
        val body = """<?xml version="1.0" encoding="utf-8" ?>
<D:propfind xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
  <D:prop>
    <D:displayname />
    <C:supported-calendar-component-set />
  </D:prop>
</D:propfind>"""
        val home = "$BASE_URL/dav/calendars/$username/"
        val xml = davRequest(home, username, appPassword, "PROPFIND", body)
        val collections = parseCollections(xml)
        val tasks = collections.firstOrNull { it.second == "Tasks" }
            ?: collections.firstOrNull()
            ?: throw IOException("No Loom task list found for $username")
        return if (tasks.first.startsWith("http")) tasks.first else BASE_URL + tasks.first
    }

    /** (href, displayname) for every VTODO collection in a PROPFIND multistatus. */
    private fun parseCollections(multistatusXml: String): List<Pair<String, String?>> {
        val parser = Xml.newPullParser()
        parser.setFeature(XmlPullParser.FEATURE_PROCESS_NAMESPACES, true)
        parser.setInput(StringReader(multistatusXml))
        val out = mutableListOf<Pair<String, String?>>()
        var inResponse = false
        var href: String? = null
        var displayName: String? = null
        var isVtodo = false
        var eventType = parser.eventType
        while (eventType != XmlPullParser.END_DOCUMENT) {
            when (eventType) {
                XmlPullParser.START_TAG -> when (parser.name) {
                    "response" -> { inResponse = true; href = null; displayName = null; isVtodo = false }
                    "href" -> if (inResponse && href == null) href = parser.nextText()
                    "displayname" -> if (inResponse && displayName == null) displayName = parser.nextText()
                    "comp" -> if (inResponse && parser.getAttributeValue(null, "name") == "VTODO") isVtodo = true
                }
                XmlPullParser.END_TAG -> if (parser.name == "response") {
                    if (inResponse && isVtodo && href != null) out.add(href to displayName)
                    inResponse = false
                }
            }
            eventType = parser.next()
        }
        return out
    }

    /**
     * Calendar-query REPORT for every VTODO in the Tasks calendar.
     * Returns the raw multistatus XML body.
     */
    fun reportTasks(username: String, appPassword: String): String {
        val body = """<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
  <D:prop>
    <D:getetag />
    <C:calendar-data />
  </D:prop>
  <C:filter>
    <C:comp-filter name="VCALENDAR">
      <C:comp-filter name="VTODO" />
    </C:comp-filter>
  </C:filter>
</C:calendar-query>"""
        return davRequest(
            discoverTasksCollection(username, appPassword),
            username, appPassword, "REPORT", body,
        )
    }

    /**
     * PUT a (modified) VTODO's .ics back to its object URL. [href] is the
     * object path from the REPORT response (e.g.
     * `/dav/calendars/rileyboughner/tasks-1/abc.ics`); a full URL
     * is accepted as-is.
     */
    fun putTask(username: String, appPassword: String, href: String, ics: String) {
        val url = if (href.startsWith("http://") || href.startsWith("https://")) href else BASE_URL + href
        davRequest(url, username, appPassword, "PUT", ics, "text/calendar; charset=utf-8")
    }

    /**
     * Extracts every (object href, calendar-data) pair from a REPORT
     * multistatus response, in document order. A response with no
     * calendar-data (or no href) is skipped.
     */
    fun extractCalendarData(multistatusXml: String): List<Pair<String, String>> {
        val parser = Xml.newPullParser()
        parser.setFeature(XmlPullParser.FEATURE_PROCESS_NAMESPACES, true)
        parser.setInput(StringReader(multistatusXml))
        val out = mutableListOf<Pair<String, String>>()
        var inResponse = false
        var href: String? = null
        var ics: String? = null
        var eventType = parser.eventType
        while (eventType != XmlPullParser.END_DOCUMENT) {
            when (eventType) {
                XmlPullParser.START_TAG -> {
                    when (parser.name) {
                        "response" -> {
                            inResponse = true
                            href = null
                            ics = null
                        }
                        "href" -> if (inResponse && href == null) href = parser.nextText()
                        "calendar-data" -> if (inResponse && ics == null) ics = parser.nextText()
                    }
                }
                XmlPullParser.END_TAG -> {
                    if (parser.name == "response") {
                        if (href != null && ics != null) out.add(href to ics)
                        inResponse = false
                    }
                }
            }
            eventType = parser.next()
        }
        return out
    }

    // OkHttp (already on the classpath via Coil) because
    // HttpURLConnection refuses PROPFIND/REPORT request methods.
    private val client = OkHttpClient.Builder()
        .connectTimeout(TIMEOUT_MS.toLong(), TimeUnit.MILLISECONDS)
        .readTimeout(TIMEOUT_MS.toLong(), TimeUnit.MILLISECONDS)
        .build()

    private fun davRequest(
        url: String,
        username: String,
        appPassword: String,
        method: String,
        body: String,
        contentType: String = "application/xml; charset=utf-8",
    ): String {
        val credentials = Base64.encodeToString(
            "$username:$appPassword".toByteArray(Charsets.UTF_8),
            Base64.NO_WRAP,
        )
        val request = Request.Builder()
            .url(url)
            .header("Authorization", "Basic $credentials")
            .header("Depth", "1")
            .method(method, body.toRequestBody(contentType.toMediaType()))
            .build()
        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) {
                throw IOException("Loom CalDAV request failed with HTTP ${response.code}")
            }
            return response.body?.string() ?: ""
        }
    }
}

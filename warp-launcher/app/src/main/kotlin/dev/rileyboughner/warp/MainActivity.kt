package dev.rileyboughner.warp

import android.annotation.SuppressLint
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.media.MediaMetadata
import android.media.session.MediaController
import android.media.session.MediaSessionManager
import android.media.session.PlaybackState
import android.os.Bundle
import android.webkit.CookieManager
import android.webkit.WebChromeClient
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.detectVerticalDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.ColorFilter
import androidx.compose.ui.graphics.ColorMatrix
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter

private val BG = Color(0xFF121212)
private val MUTED = Color(0xFFA7A7A7)

/** Swipe pages, left to right. Null url = native main page. */
private data class WarpPage(val name: String, val url: String?)

private val PAGES = listOf(
    // Native custom HA frontend, not stock HA UI.
    WarpPage("Home Assistant", null),
    WarpPage("Main", null),
    // Native pages (Pages.kt): WebView embedding of the standalone
    // calendar./tasks./inbox. shells never painted their body.
    WarpPage("Calendar", null),
    WarpPage("Todo", null),
    WarpPage("Inbox", null),
    WarpPage("Dashboard", "https://dashboard.rileyboughner.dev"),
)
private const val MAIN_PAGE = 1

/** Bumped on every HOME press so the pager returns to Main. */
object HomeSignal {
    val count = androidx.compose.runtime.mutableStateOf(0)
}

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        CookieManager.getInstance().setAcceptCookie(true)
        setContent { WarpApp() }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        HomeSignal.count.value++
    }
}

data class NowPlaying(
    val title: String,
    val artist: String?,
    val pkg: String,
    val playing: Boolean,
    val positionMs: Long,
    val durationMs: Long,
    val artwork: Bitmap?,
    val controller: MediaController,
)

/** True once Riley grants Warp notification access (media sessions). */
fun hasNotificationAccess(ctx: Context): Boolean =
    androidx.core.app.NotificationManagerCompat
        .getEnabledListenerPackages(ctx).contains(ctx.packageName)

private val artworkUriCache = java.util.concurrent.ConcurrentHashMap<String, Bitmap>()

fun readNowPlaying(ctx: Context): NowPlaying? {
    return try {
        val manager = ctx.getSystemService(MediaSessionManager::class.java)
        val component = ComponentName(ctx, NowPlayingListener::class.java)
        val sessions = manager.getActiveSessions(component)
        // A real app session always beats the KDE Connect mirror,
        // playing or paused: the mirror's title is just the app name
        // ("Reel") and its position/duration are unreliable, so it
        // only shows when no real session exists. (0.6.0 scored
        // playing +100, so a playing mirror flipped the card away
        // from the rich paused Reel session -- "Family Guy only
        // shows when paused, playing just says Reel.")
        fun hasTitle(c: MediaController): Boolean {
            val m = c.metadata ?: return false
            val t = m.getString(MediaMetadata.METADATA_KEY_TITLE)
                ?: m.getString(MediaMetadata.METADATA_KEY_DISPLAY_TITLE)
            return !t.isNullOrBlank()
        }
        val real = sessions.filter {
            it.packageName != "org.kde.kdeconnect_tp" && hasTitle(it)
        }
        val pool = real.ifEmpty { sessions }
        fun score(c: MediaController): Int {
            val st = c.playbackState?.state
            var n = when (st) {
                PlaybackState.STATE_PLAYING -> 100
                PlaybackState.STATE_PAUSED -> 50
                else -> 0
            }
            val m = c.metadata ?: return n
            val title = m.getString(MediaMetadata.METADATA_KEY_TITLE)
                ?: m.getString(MediaMetadata.METADATA_KEY_DISPLAY_TITLE)
            if (!title.isNullOrBlank()) n += 10
            if (m.getString(MediaMetadata.METADATA_KEY_ARTIST) != null) n += 5
            if (m.getString(MediaMetadata.METADATA_KEY_ALBUM) != null) n += 3
            if (m.getLong(MediaMetadata.METADATA_KEY_DURATION) > 0) n += 5
            if (m.getBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART) != null ||
                m.getBitmap(MediaMetadata.METADATA_KEY_ART) != null
            ) n += 5
            return n
        }
        val active = pool.maxByOrNull { score(it) } ?: return null
        val meta = active.metadata ?: return null
        val title = meta.getString(MediaMetadata.METADATA_KEY_TITLE)
            ?: meta.getString(MediaMetadata.METADATA_KEY_DISPLAY_TITLE)
            ?: meta.getString(MediaMetadata.METADATA_KEY_ALBUM)
            ?: return null
        val state = active.playbackState
        val position = if (state != null &&
            state.state == PlaybackState.STATE_PLAYING
        ) {
            val elapsed = android.os.SystemClock.elapsedRealtime() -
                state.lastPositionUpdateTime
            state.position + (elapsed * state.playbackSpeed).toLong()
        } else {
            state?.position ?: 0L
        }
        var artwork = meta.getBitmap(
            MediaMetadata.METADATA_KEY_ALBUM_ART,
        ) ?: meta.getBitmap(MediaMetadata.METADATA_KEY_ART)
            ?: meta.getBitmap(MediaMetadata.METADATA_KEY_DISPLAY_ICON)
        if (artwork == null) {
            val uri = meta.getString(
                MediaMetadata.METADATA_KEY_ALBUM_ART_URI,
            ) ?: meta.getString(MediaMetadata.METADATA_KEY_ART_URI)
                ?: meta.getString(
                    MediaMetadata.METADATA_KEY_DISPLAY_ICON_URI,
                )
            if (uri != null) {
                artwork = artworkUriCache[uri]
                if (artwork == null) {
                    Thread {
                        try {
                            val bmp = java.net.URL(uri).openStream().use {
                                android.graphics.BitmapFactory.decodeStream(it)
                            }
                            if (bmp != null) artworkUriCache[uri] = bmp
                        } catch (e: Exception) {
                            // Artwork is decorative; title still shows.
                        }
                    }.start()
                }
            }
        }
        val sourceLabel = try {
            val pm = ctx.packageManager
            pm.getApplicationLabel(
                pm.getApplicationInfo(active.packageName, 0),
            ).toString()
        } catch (e: Exception) {
            null
        }
        NowPlaying(
            title = title,
            artist = meta.getString(MediaMetadata.METADATA_KEY_ARTIST)
                ?: meta.getString(
                    MediaMetadata.METADATA_KEY_DISPLAY_SUBTITLE,
                )
                ?: meta.getString(MediaMetadata.METADATA_KEY_ALBUM)
                ?.takeIf { it != title }
                ?: meta.getString(
                    MediaMetadata.METADATA_KEY_DISPLAY_DESCRIPTION,
                )
                ?: sourceLabel?.takeIf { it != title },
            pkg = active.packageName,
            playing = state?.state == PlaybackState.STATE_PLAYING,
            positionMs = position.coerceAtLeast(0L),
            durationMs = meta.getLong(
                MediaMetadata.METADATA_KEY_DURATION,
            ).coerceAtLeast(0L),
            artwork = artwork,
            controller = active,
        )
    } catch (e: Exception) {
        null
    }
}

fun expandNotifications(ctx: Context) {
    try {
        val sb = ctx.getSystemService("statusbar")
        sb.javaClass.getMethod("expandNotificationsPanel").invoke(sb)
    } catch (e: Exception) {
        // Reflection blocked on some builds; swipe-down just no-ops.
    }
}

/** Append ?warp=1 (hash-safe) so fleet apps know they are inside Warp. */
fun warpUrl(url: String): String {
    if (url.contains("warp=1")) return url
    val hashIdx = url.indexOf('#')
    val base = if (hashIdx >= 0) url.substring(0, hashIdx) else url
    val hash = if (hashIdx >= 0) url.substring(hashIdx) else ""
    val sep = if (base.contains('?')) "&" else "?"
    return "$base${sep}warp=1$hash"
}

/** Unified fleet token CSS injected as a safety net on every page load. */
fun warpTokenScript(theme: FleetTheme): String {
    val accentHex = String.format("#%06X", 0xFFFFFF and theme.accent.toArgb())
    val glass = theme.glass.coerceIn(0.03f, 0.3f)
    val radius = theme.radius.coerceIn(0, 24)
    val css = ":root{--bg:#121212;--surface:#18181a;" +
        "--glass:rgba(255,255,255,${"%.3f".format(glass)});" +
        "--glass-hover:rgba(255,255,255,${"%.3f".format(glass + 0.04f)});" +
        "--border:rgba(255,255,255,.08);--muted:#a7a7a7;" +
        "--accent:$accentHex;--radius-card:${radius}px;" +
        "--radius-btn:${radius}px;--radius-pill:999px}" +
        "html.warp [data-warp-hide],html.warp .install-button," +
        "html.warp #install-btn,html.warp .install-app" +
        "{display:none!important}"
    return "(function(){document.documentElement.classList.add('warp');" +
        "var s=document.getElementById('warp-tokens');" +
        "if(!s){s=document.createElement('style');s.id='warp-tokens';" +
        "document.head.appendChild(s)}s.textContent='$css';" +
        "document.querySelectorAll('button,a').forEach(function(el){" +
        "if(/^install( app)?$/i.test((el.textContent||'').trim()))" +
        "el.style.display='none'});})()"
}

@SuppressLint("SetJavaScriptEnabled")
fun makeWebView(
    ctx: Context,
    url: String,
    themeProvider: () -> FleetTheme,
): WebView {
    val web = WebView(ctx)
    web.settings.javaScriptEnabled = true
    web.settings.domStorageEnabled = true
    web.settings.mediaPlaybackRequiresUserGesture = false
    web.settings.useWideViewPort = true
    // Overview mode zoomed pages out / mis-measured list viewports.
    web.settings.loadWithOverviewMode = false
    web.settings.textZoom = 100
    web.settings.setSupportZoom(false)
    web.settings.builtInZoomControls = false
    web.settings.displayZoomControls = false
    web.overScrollMode = android.view.View.OVER_SCROLL_NEVER
    web.settings.userAgentString =
        web.settings.userAgentString + " Warp/1"
    web.setBackgroundColor(android.graphics.Color.parseColor("#121212"))
    CookieManager.getInstance().setAcceptThirdPartyCookies(web, true)
    web.webViewClient = object : WebViewClient() {
        override fun onPageFinished(view: WebView?, finishedUrl: String?) {
            view?.evaluateJavascript(warpTokenScript(themeProvider()), null)
            CookieManager.getInstance().flush()
        }
    }
    web.webChromeClient = WebChromeClient()
    web.loadUrl(warpUrl(url))
    return web
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun WarpApp() {
    val ctx = LocalContext.current
    var theme by remember { mutableStateOf(FleetTheme()) }
    var apps by remember { mutableStateOf<List<AppEntry>>(emptyList()) }
    var drawerOpen by remember { mutableStateOf(false) }
    var query by remember { mutableStateOf("") }
    var nowPlaying by remember { mutableStateOf<NowPlaying?>(null) }
    var tick by remember { mutableStateOf(0) }
    var signInOpen by remember { mutableStateOf(false) }
    var ssoUser by remember { mutableStateOf(Sso.signedInUser(ctx)) }
    LaunchedEffect(ssoUser) {
        val prefs2 = ctx.getSharedPreferences("warp", Context.MODE_PRIVATE)
        UniversalSearch.weaveToken = prefs2.getString("weave_token", null)
        UniversalSearch.reelToken = prefs2.getString("reel_token", null)
    }
    val scope = rememberCoroutineScope()
    val pager = rememberPagerState(initialPage = MAIN_PAGE) { PAGES.size }
    // One kept-alive WebView per web page: session + scroll survive swipes.
    val webViews = remember { HashMap<String, WebView>() }
    val themeState = rememberUpdatedState(theme)
    LaunchedEffect(pager.isScrollInProgress, pager.currentPage) {
        if (!pager.isScrollInProgress) {
            PAGES.getOrNull(pager.currentPage)?.url?.let { url ->
                webViews[url]?.let { web ->
                    web.onResume()
                    web.resumeTimers()
                }
            }
            CookieManager.getInstance().flush()
        }
    }
    val lifecycleOwner = ctx as ComponentActivity
    DisposableEffect(lifecycleOwner) {
        val observer = androidx.lifecycle.LifecycleEventObserver { _, event ->
            when (event) {
                androidx.lifecycle.Lifecycle.Event.ON_RESUME -> {
                    webViews.values.forEach {
                        it.onResume()
                        it.resumeTimers()
                    }
                }
                androidx.lifecycle.Lifecycle.Event.ON_PAUSE ->
                    CookieManager.getInstance().flush()
                else -> {}
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

    var wallpaper by remember {
        mutableStateOf<ImageBitmap?>(WallpaperSync.cached(ctx))
    }

    LaunchedEffect(Unit) { apps = Fleet.loadApps(ctx) }
    LaunchedEffect(Unit) {
        while (true) {
            theme = Fleet.fetchTheme(ctx)
            wallpaper = WallpaperSync.sync(ctx) ?: wallpaper
            nowPlaying = readNowPlaying(ctx)
            delay(60_000)
        }
    }
    LaunchedEffect(Unit) {
        while (true) {
            delay(1_000)
            tick++
            nowPlaying = readNowPlaying(ctx)
        }
    }

    LaunchedEffect(HomeSignal.count.value) {
        if (HomeSignal.count.value > 0) {
            drawerOpen = false
            query = ""
            pager.animateScrollToPage(MAIN_PAGE)
        }
    }

    BackHandler(enabled = signInOpen) { signInOpen = false }
    BackHandler(enabled = drawerOpen) {
        drawerOpen = false
        query = ""
    }
    BackHandler(
        enabled = !signInOpen && !drawerOpen &&
            pager.currentPage != MAIN_PAGE,
    ) {
        scope.launch { pager.animateScrollToPage(MAIN_PAGE) }
    }

    val radius = theme.radius.coerceIn(0, 24).dp
    val glass = Color.White.copy(alpha = theme.glass.coerceIn(0.03f, 0.3f))

    Box(modifier = Modifier.fillMaxSize().background(BG)) {
        wallpaper?.let { wp ->
            Image(
                bitmap = wp,
                contentDescription = null,
                contentScale = ContentScale.Crop,
                modifier = Modifier.fillMaxSize(),
            )
            Box(
                modifier = Modifier.fillMaxSize()
                    .background(Color.Black.copy(alpha = 0.48f)),
            )
        }
        HorizontalPager(
            state = pager,
            modifier = Modifier.fillMaxSize(),
            // Neighbors pre-created so swipes are instant; normal pager
            // swipe on every page (edge-swipe paging in 0.3.0 was worse).
            beyondViewportPageCount = 1,
        ) { page ->
            val warpPage = PAGES[page]
            if (page == 0) {
                HaScreen(theme = theme, glass = glass, radius = radius)
            } else if (warpPage.name == "Calendar") {
                CalendarScreen(theme = theme, glass = glass, radius = radius)
            } else if (warpPage.name == "Todo") {
                TodoScreen(theme = theme, glass = glass, radius = radius)
            } else if (warpPage.name == "Inbox") {
                InboxScreen(theme = theme, glass = glass, radius = radius)
            } else if (warpPage.url == null) {
                Box(
                    modifier = Modifier
                        .fillMaxSize()
                        .background(
                            Brush.radialGradient(
                                colors = listOf(
                                    theme.accent.copy(alpha = 0.10f), Color.Transparent,
                                ),
                                radius = 1400f,
                            ),
                        ),
                ) {
                    HomeScreen(
                        theme = theme, glass = glass, radius = radius,
                        nowPlaying = nowPlaying,
                        apps = apps, tick = tick,
                        onOpenDrawer = { drawerOpen = true },
                        onSwipeDown = { expandNotifications(ctx) },
                        ssoUser = ssoUser,
                        onSignIn = { signInOpen = true },
                    )
                }
            } else {
                // Dashboard: the one remaining WebView page (renders
                // fine; Calendar/Todo/Inbox are native now).
                Box(modifier = Modifier.fillMaxSize().background(BG)) {
                    AndroidView(
                        factory = {
                            webViews.getOrPut(warpPage.url!!) {
                                makeWebView(ctx, warpPage.url) {
                                    themeState.value
                                }
                            }
                        },
                        modifier = Modifier.fillMaxSize()
                            .statusBarsPadding()
                            .navigationBarsPadding(),
                    )
                }
            }
        }

        AnimatedVisibility(
            visible = drawerOpen,
            enter = slideInVertically(initialOffsetY = { it }) + fadeIn(),
            exit = slideOutVertically(targetOffsetY = { it }) + fadeOut(),
        ) {
            Drawer(
                theme = theme, glass = glass, radius = radius,
                apps = apps, query = query,
                onQuery = { query = it },
                onLaunch = { app ->
                    drawerOpen = false
                    query = ""
                    Fleet.launchApp(ctx, app.packageName)
                },
                onOpenUrl = { url ->
                    drawerOpen = false
                    query = ""
                    // Open the app itself, never wrapped in Warp.
                    Fleet.openUrl(ctx, url, apps)
                },
                onOpenWeb = { q ->
                    drawerOpen = false
                    query = ""
                    Fleet.openWeb(ctx, q)
                },
                ssoUser = ssoUser,
                onSignOut = {
                    Sso.signOut(ctx)
                    ssoUser = null
                    drawerOpen = false
                    query = ""
                    webViews.values.forEach { it.reload() }
                },
                onPin = {},
            )
        }

        if (signInOpen) {
            SignInOverlay(
                theme = theme, glass = glass, radius = radius,
                onClose = { signInOpen = false },
                onDone = { user ->
                    ssoUser = user
                    signInOpen = false
                    webViews.values.forEach { it.reload() }
                },
            )
        }
    }
}


/** Fixed dock, left to right (Riley, Dec 20 2026). */
private data class DockSpec(
    val display: String,
    val labels: List<String>,
    val packages: List<String>,
    val url: String?,
)

private val DOCK_SPECS = listOf(
    DockSpec(
        "Messages", listOf("Messages"),
        listOf("com.google.android.apps.messaging"), null,
    ),
    DockSpec(
        "Muse", listOf("Muse"),
        listOf("com.facebook.aura"), "https://muse.ai",
    ),
    DockSpec(
        "Weave", listOf("Weave"), emptyList(),
        "https://weave.rileyboughner.dev",
    ),
    DockSpec(
        "Maps", listOf("Maps", "Google Maps"),
        listOf("com.google.android.apps.maps"), null,
    ),
)

@Composable
fun HomeScreen(
    theme: FleetTheme,
    glass: Color,
    radius: androidx.compose.ui.unit.Dp,
    nowPlaying: NowPlaying?,
    apps: List<AppEntry>,
    tick: Int,
    onOpenDrawer: () -> Unit,
    onSwipeDown: () -> Unit,
    ssoUser: String?,
    onSignIn: () -> Unit,
) {
    val ctx = LocalContext.current
    val now = remember(tick) { LocalDateTime.now() }
    var dragTotal by remember { mutableStateOf(0f) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .statusBarsPadding()
            .navigationBarsPadding()
            .pointerInput(Unit) {
                detectVerticalDragGestures(
                    onDragStart = { dragTotal = 0f },
                    onDragEnd = {
                        when {
                            dragTotal < -120f -> onOpenDrawer()
                            dragTotal > 120f -> onSwipeDown()
                        }
                        dragTotal = 0f
                    },
                    onVerticalDrag = { _, amount -> dragTotal += amount },
                )
            }
            .padding(horizontal = 20.dp),
    ) {
        Spacer(Modifier.height(56.dp))
        Text(
            text = now.format(DateTimeFormatter.ofPattern("EEEE, MMMM d")),
            color = MUTED, fontSize = 15.sp,
        )
        Text(
            text = now.format(DateTimeFormatter.ofPattern("h:mm")),
            color = Color.White, fontSize = 76.sp,
            fontWeight = FontWeight.Light,
        )
        Spacer(Modifier.height(20.dp))

        if (nowPlaying != null) {
            PlayerCard(
                theme = theme, glass = glass, radius = radius,
                nowPlaying = nowPlaying,
                onOpenApp = {
                    if (!Fleet.launchApp(ctx, nowPlaying.pkg)) {
                        Fleet.launchFleet(
                            ctx,
                            FLEET_APPS.first { it.name == "Weave" },
                            apps,
                        )
                    }
                },
            )
            Spacer(Modifier.height(12.dp))
        } else if (!hasNotificationAccess(ctx)) {
            GlanceCard(glass, radius, onClick = {
                try {
                    ctx.startActivity(
                        Intent(
                            android.provider.Settings
                                .ACTION_NOTIFICATION_LISTENER_SETTINGS,
                        ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                    )
                } catch (e: Exception) {
                    // Settings route missing; card just no-ops.
                }
            }) {
                Text("PLAYER", color = theme.accent, fontSize = 11.sp,
                    fontWeight = FontWeight.Bold, letterSpacing = 2.sp)
                Text("Show what's playing here", color = Color.White,
                    fontSize = 16.sp, fontWeight = FontWeight.Medium)
                Text(
                    "Tap to enable Warp in notification access — " +
                        "one time, then music/podcasts show on Main",
                    color = MUTED, fontSize = 13.sp,
                )
            }
            Spacer(Modifier.height(12.dp))
        }

        if (ssoUser == null) {
            GlanceCard(glass, radius, onClick = onSignIn) {
                Text("FLEET", color = theme.accent, fontSize = 11.sp,
                    fontWeight = FontWeight.Bold, letterSpacing = 2.sp)
                Text("Sign in once for every app", color = Color.White,
                    fontSize = 16.sp, fontWeight = FontWeight.Medium)
                Text("Calendar, Todo, Inbox, Dashboard, search",
                    color = MUTED, fontSize = 13.sp)
            }
            Spacer(Modifier.height(12.dp))
        }

        Spacer(Modifier.weight(1f))

        // Universal search pill
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(999.dp))
                .background(glass)
                .border(1.dp, Color.White.copy(alpha = 0.08f),
                    RoundedCornerShape(999.dp))
                .clickable { onOpenDrawer() }
                .padding(horizontal = 20.dp, vertical = 14.dp),
        ) {
            Text("Search everything", color = MUTED, fontSize = 15.sp)
        }
        Spacer(Modifier.height(14.dp))

        // Dock: Messages, Muse, Weave, Maps (Riley, Dec 20 2026).
        // Icons themed fleet-style: grayscale glyph in a glass tile
        // with the fleet radius/border, consistent labels.
        val grayscale = remember {
            ColorFilter.colorMatrix(
                ColorMatrix().apply { setToSaturation(0f) },
            )
        }
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(radius))
                .background(glass)
                .border(1.dp, Color.White.copy(alpha = 0.08f),
                    RoundedCornerShape(radius))
                .padding(vertical = 12.dp),
            horizontalArrangement = Arrangement.SpaceEvenly,
        ) {
            DOCK_SPECS.forEach { spec ->
                val app = spec.packages.firstNotNullOfOrNull { pkg ->
                    apps.firstOrNull { it.packageName == pkg }
                } ?: spec.labels.firstNotNullOfOrNull { label ->
                    apps.firstOrNull {
                        it.label.equals(label, ignoreCase = true)
                    }
                }
                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    modifier = Modifier.width(72.dp).clickable {
                        val launched = app?.let {
                            Fleet.launchApp(ctx, it.packageName)
                        } ?: false
                        if (!launched && spec.url != null) {
                            Fleet.openUrl(ctx, spec.url, apps)
                        }
                    },
                ) {
                    Box(
                        modifier = Modifier.size(56.dp)
                            .clip(RoundedCornerShape(radius))
                            .background(
                                Color.White.copy(alpha = 0.10f),
                            )
                            .border(
                                1.dp,
                                Color.White.copy(alpha = 0.10f),
                                RoundedCornerShape(radius),
                            ),
                        contentAlignment = Alignment.Center,
                    ) {
                        if (app?.icon != null) {
                            Image(
                                bitmap = app.icon,
                                contentDescription = spec.display,
                                colorFilter = grayscale,
                                modifier = Modifier.size(36.dp)
                                    .clip(RoundedCornerShape(radius)),
                            )
                        } else {
                            Text(
                                spec.display.take(1),
                                color = theme.accent,
                                fontSize = 22.sp,
                                fontWeight = FontWeight.Bold,
                            )
                        }
                    }
                    Spacer(Modifier.height(5.dp))
                    Text(
                        spec.display, color = MUTED, fontSize = 11.sp,
                        maxLines = 1, overflow = TextOverflow.Ellipsis,
                    )
                }
            }
        }
        Spacer(Modifier.height(28.dp))
    }
}

@Composable
fun PlayerCard(
    theme: FleetTheme,
    glass: Color,
    radius: androidx.compose.ui.unit.Dp,
    nowPlaying: NowPlaying,
    onOpenApp: () -> Unit,
) {
    val controls = nowPlaying.controller.transportControls
    var scrubbing by remember(nowPlaying.title) {
        mutableStateOf<Float?>(null)
    }
    fun fmt(ms: Long): String {
        val total = (ms / 1000).coerceAtLeast(0)
        val h = total / 3600
        val m = (total % 3600) / 60
        val sec = total % 60
        return if (h > 0) {
            "%d:%02d:%02d".format(h, m, sec)
        } else {
            "%d:%02d".format(m, sec)
        }
    }
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(radius))
            .background(glass)
            .border(1.dp, Color.White.copy(alpha = 0.08f),
                RoundedCornerShape(radius))
            .padding(horizontal = 18.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            modifier = Modifier.fillMaxWidth()
                .clickable { onOpenApp() },
        ) {
            nowPlaying.artwork?.let { art ->
                Image(
                    bitmap = art.asImageBitmap(),
                    contentDescription = null,
                    modifier = Modifier.size(52.dp)
                        .clip(RoundedCornerShape(radius)),
                )
                Spacer(Modifier.width(14.dp))
            }
            Column(Modifier.weight(1f)) {
                Text(
                    if (nowPlaying.playing) "NOW PLAYING" else "PAUSED",
                    color = theme.accent, fontSize = 11.sp,
                    fontWeight = FontWeight.Bold, letterSpacing = 2.sp,
                )
                Text(
                    nowPlaying.title,
                    color = Color.White, fontSize = 16.sp,
                    fontWeight = FontWeight.Medium,
                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
                nowPlaying.artist?.let {
                    Text(it, color = MUTED, fontSize = 13.sp,
                        maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
        }
        if (nowPlaying.durationMs > 0) {
            val fraction = scrubbing ?: (
                nowPlaying.positionMs.toFloat() /
                    nowPlaying.durationMs.toFloat()
                ).coerceIn(0f, 1f)
            SeekBar(
                fraction = fraction,
                accent = theme.accent,
                onScrub = { scrubbing = it },
                onSeek = { f ->
                    controls.seekTo((f * nowPlaying.durationMs).toLong())
                    scrubbing = null
                },
            )
            Row {

                Text(
                    fmt(
                        scrubbing?.let {
                            (it * nowPlaying.durationMs).toLong()
                        } ?: nowPlaying.positionMs,
                    ),
                    color = MUTED, fontSize = 12.sp,
                )
                Spacer(Modifier.weight(1f))
                Text(fmt(nowPlaying.durationMs), color = MUTED,
                    fontSize = 12.sp)
            }
        }
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.Center,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            PlayerButton("prev", theme, glass, radius, 48.dp) {
                controls.skipToPrevious()
            }
            Spacer(Modifier.width(18.dp))
            PlayerButton(
                if (nowPlaying.playing) "pause" else "play",
                theme, glass, radius, 60.dp,
            ) {
                if (nowPlaying.playing) controls.pause()
                else controls.play()
            }
            Spacer(Modifier.width(18.dp))
            PlayerButton("next", theme, glass, radius, 48.dp) {
                controls.skipToNext()
            }
        }
    }
}

@Composable
fun PlayerButton(
    kind: String,
    theme: FleetTheme,
    glass: Color,
    radius: androidx.compose.ui.unit.Dp,
    size: androidx.compose.ui.unit.Dp,
    onClick: () -> Unit,
) {
    Box(
        modifier = Modifier.size(size)
            .clip(CircleShape)
            .background(glass)
            .border(1.dp, Color.White.copy(alpha = 0.08f), CircleShape)
            .clickable { onClick() },
        contentAlignment = Alignment.Center,
    ) {
        // Drawn icons: the unicode glyphs rendered as color emoji
        // (blue pause) or mismatched text symbols.
        Canvas(Modifier.size(24.dp)) {
            val w = this.size.width
            val h = this.size.height
            val c = theme.accent
            fun triangle(x0: Float, x1: Float) {
                val path = Path().apply {
                    moveTo(x0, h * 0.18f)
                    lineTo(x1, h * 0.5f)
                    lineTo(x0, h * 0.82f)
                    close()
                }
                drawPath(path, c)
            }
            fun bar(x: Float) {
                drawRect(c, Offset(x, h * 0.18f),
                    Size(w * 0.14f, h * 0.64f))
            }
            when (kind) {
                "play" -> triangle(w * 0.28f, w * 0.80f)
                "pause" -> {
                    bar(w * 0.26f)
                    bar(w * 0.60f)
                }
                "prev" -> {
                    bar(w * 0.14f)
                    val path = Path().apply {
                        moveTo(w * 0.86f, h * 0.18f)
                        lineTo(w * 0.36f, h * 0.5f)
                        lineTo(w * 0.86f, h * 0.82f)
                        close()
                    }
                    drawPath(path, c)
                }
                "next" -> {
                    triangle(w * 0.14f, w * 0.64f)
                    bar(w * 0.72f)
                }
            }
        }
    }
}

/** Round-thumb seek bar; Material Slider's thumb is a vertical bar. */
@Composable
fun SeekBar(
    fraction: Float,
    accent: Color,
    onScrub: (Float?) -> Unit,
    onSeek: (Float) -> Unit,
) {
    BoxWithConstraints(
        modifier = Modifier.fillMaxWidth().height(28.dp),
        contentAlignment = Alignment.CenterStart,
    ) {
        val widthPx = with(LocalDensity.current) { maxWidth.toPx() }
        fun fracAt(x: Float) = (x / widthPx).coerceIn(0f, 1f)
        var lastScrub = fraction
        val trackWidth = maxWidth
        Box(
            modifier = Modifier.fillMaxSize()
                .pointerInput(Unit) {
                    detectTapGestures { offset -> onSeek(fracAt(offset.x)) }
                }
                .pointerInput(Unit) {
                    detectHorizontalDragGestures(
                        onDragStart = { offset ->
                            lastScrub = fracAt(offset.x)
                            onScrub(lastScrub)
                        },
                        onHorizontalDrag = { change, _ ->
                            lastScrub = fracAt(change.position.x)
                            onScrub(lastScrub)
                        },
                        onDragEnd = { onSeek(lastScrub) },
                        onDragCancel = { onScrub(null) },
                    )
                },
            contentAlignment = Alignment.CenterStart,
        ) {
            Box(
                Modifier.fillMaxWidth().height(4.dp)
                    .clip(RoundedCornerShape(999.dp))
                    .background(Color.White.copy(alpha = 0.18f)),
            )
            Box(
                Modifier.width(trackWidth * fraction).height(4.dp)
                    .clip(RoundedCornerShape(999.dp))
                    .background(accent),
            )
            Box(
                Modifier
                    .offset(x = (trackWidth - 18.dp) * fraction)
                    .size(18.dp)
                    .clip(CircleShape)
                    .background(accent),
            )
        }
    }
}

@Composable
fun GlanceCard(
    glass: Color,
    radius: androidx.compose.ui.unit.Dp,
    onClick: () -> Unit,
    content: @Composable () -> Unit,
) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(radius))
            .background(glass)
            .border(1.dp, Color.White.copy(alpha = 0.08f),
                RoundedCornerShape(radius))
            .clickable { onClick() }
            .padding(horizontal = 18.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(3.dp),
    ) {
        content()
    }
}

@Composable
fun AppIcon(app: AppEntry, size: androidx.compose.ui.unit.Dp, onClick: () -> Unit) {
    Box(
        modifier = Modifier.size(size).clickable { onClick() },
        contentAlignment = Alignment.Center,
    ) {
        if (app.icon != null) {
            Image(bitmap = app.icon, contentDescription = app.label,
                modifier = Modifier.size(size))
        } else {
            Text(app.label.take(1), color = Color.White, fontSize = 22.sp)
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun Drawer(
    theme: FleetTheme,
    glass: Color,
    radius: androidx.compose.ui.unit.Dp,
    apps: List<AppEntry>,
    query: String,
    onQuery: (String) -> Unit,
    onLaunch: (AppEntry) -> Unit,
    onOpenUrl: (String) -> Unit,
    onOpenWeb: (String) -> Unit,
    ssoUser: String?,
    onSignOut: () -> Unit,
    onPin: (AppEntry) -> Unit,
) {
    val keyboard = LocalSoftwareKeyboardController.current
    val focus = remember { FocusRequester() }
    LaunchedEffect(Unit) { focus.requestFocus() }

    var outcome by remember { mutableStateOf(SearchOutcome()) }
    LaunchedEffect(query) {
        val q = query.trim()
        if (q.length < 2) {
            outcome = SearchOutcome()
            return@LaunchedEffect
        }
        outcome = outcome.copy(loading = true)
        delay(350)
        outcome = UniversalSearch.search(q)
    }

    val filtered = remember(apps, query) {
        if (query.isBlank()) apps
        else apps.filter { it.label.contains(query, ignoreCase = true) }
            .sortedWith(
                compareBy(
                    { !it.label.startsWith(query, ignoreCase = true) },
                    { it.label.lowercase() },
                ),
            )
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            // Opaque: translucent drawer bled Main text through results.
            .background(BG)
            .statusBarsPadding()
            .navigationBarsPadding()
            .padding(horizontal = 16.dp),
    ) {
        Spacer(Modifier.height(12.dp))
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(999.dp))
                .background(glass)
                .border(1.dp, theme.accent.copy(alpha = 0.5f),
                    RoundedCornerShape(999.dp))
                .padding(horizontal = 20.dp, vertical = 14.dp),
        ) {
            if (query.isEmpty()) {
                Text("Search everything", color = MUTED, fontSize = 16.sp)
            }
            BasicTextField(
                value = query,
                onValueChange = onQuery,
                singleLine = true,
                textStyle = TextStyle(color = Color.White, fontSize = 16.sp),
                cursorBrush = SolidColor(theme.accent),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Go),
                keyboardActions = KeyboardActions(
                    onGo = {
                        filtered.firstOrNull()?.let(onLaunch)
                            ?: outcome.hits.firstOrNull()?.let {
                                onOpenUrl(it.url)
                            }
                            ?: query.trim().takeIf { it.isNotEmpty() }
                                ?.let(onOpenWeb)
                    },
                ),
                modifier = Modifier.fillMaxWidth().focusRequester(focus),
            )
        }
        Spacer(Modifier.height(10.dp))

        if (query.isBlank()) {
            Text(
                "Music, shows, files, events, tasks, recipes, photos, web… " +
                    "Dock: Messages, Muse, Weave, Maps",
                color = MUTED, fontSize = 12.sp,
            )
            Spacer(Modifier.height(8.dp))
            LazyVerticalGrid(
                columns = GridCells.Fixed(4),
                modifier = Modifier.fillMaxWidth().weight(1f),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(16.dp),
            ) {
                items(filtered, key = { it.packageName }) { app ->
                    AppCell(app, radius,
                        onClick = {
                            keyboard?.hide()
                            onLaunch(app)
                        },
                        onLongClick = { onPin(app) })
                }
            }
        } else {
            LazyColumn(modifier = Modifier.fillMaxWidth().weight(1f)) {
                if (filtered.isNotEmpty()) {
                    item {
                        GroupHeader("Apps", theme)
                    }
                    items(filtered.take(8), key = { "app-" + it.packageName }) { app ->
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            modifier = Modifier
                                .fillMaxWidth()
                                .clip(RoundedCornerShape(radius))
                                .combinedClickable(
                                    onClick = {
                                        keyboard?.hide()
                                        onLaunch(app)
                                    },
                                    onLongClick = { onPin(app) },
                                )
                                .padding(horizontal = 10.dp, vertical = 8.dp),
                        ) {
                            if (app.icon != null) {
                                Image(app.icon, app.label,
                                    modifier = Modifier.size(36.dp))
                            }
                            Spacer(Modifier.size(12.dp))
                            Text(app.label, color = Color.White,
                                fontSize = 16.sp)
                        }
                    }
                }

                if (outcome.loading) {
                    item {
                        Text(
                            "Searching fleet…",
                            color = MUTED, fontSize = 13.sp,
                            modifier = Modifier.padding(vertical = 12.dp),
                        )
                    }
                }

                outcome.hits.groupBy { it.group }.forEach { (group, hits) ->
                    item(key = "h-$group") { GroupHeader(group, theme) }
                    items(hits, key = { group + it.title + it.subtitle }) { hit ->
                        Column(
                            modifier = Modifier
                                .fillMaxWidth()
                                .clip(RoundedCornerShape(radius))
                                .clickable {
                                    keyboard?.hide()
                                    onOpenUrl(hit.url)
                                }
                                .padding(horizontal = 10.dp, vertical = 8.dp),
                        ) {
                            Text(
                                hit.title, color = Color.White,
                                fontSize = 16.sp, maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                            hit.subtitle?.let {
                                Text(
                                    it, color = MUTED, fontSize = 13.sp,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                        }
                    }
                }

                if (outcome.needsLogin.isNotEmpty()) {
                    item(key = "login") {
                        GroupHeader("Sign in to search", theme)
                    }
                    items(outcome.needsLogin, key = { it.first }) { (name, url) ->
                        Text(
                            "Sign in to $name",
                            color = theme.accent, fontSize = 15.sp,
                            modifier = Modifier
                                .fillMaxWidth()
                                .clickable {
                                    keyboard?.hide()
                                    onOpenUrl(url)
                                }
                                .padding(horizontal = 10.dp, vertical = 10.dp),
                        )
                    }
                }
                // Web last: fleet results first, Vivaldi fallback.
                item(key = "web-h") { GroupHeader("Web", theme) }
                item(key = "web-row") {
                    val q = query.trim()
                    val asUrl = Fleet.looksLikeUrl(q)
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(radius))
                            .clickable {
                                keyboard?.hide()
                                onOpenWeb(q)
                            }
                            .padding(horizontal = 10.dp, vertical = 8.dp),
                    ) {
                        Text(
                            if (asUrl) "Open $q" else "Search \u201C$q\u201D",
                            color = Color.White, fontSize = 16.sp,
                            maxLines = 1, overflow = TextOverflow.Ellipsis,
                        )
                        Text(
                            "in Vivaldi", color = MUTED, fontSize = 13.sp,
                        )
                    }
                }
                item { Spacer(Modifier.height(32.dp)) }
            }
        }

        if (ssoUser != null) {
            Text(
                "Sign out",
                color = MUTED, fontSize = 13.sp,
                modifier = Modifier
                    .clickable { onSignOut() }
                    .padding(vertical = 14.dp),
            )
        }
    }
}

@Composable
fun GroupHeader(name: String, theme: FleetTheme) {
    Text(
        name.uppercase(),
        color = theme.accent, fontSize = 11.sp,
        fontWeight = FontWeight.Bold, letterSpacing = 2.sp,
        modifier = Modifier.padding(top = 16.dp, bottom = 4.dp),
    )
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
fun AppCell(
    app: AppEntry,
    radius: androidx.compose.ui.unit.Dp,
    onClick: () -> Unit,
    onLongClick: () -> Unit,
) {
    Column(
        horizontalAlignment = Alignment.CenterHorizontally,
        modifier = Modifier
            .clip(RoundedCornerShape(radius))
            .combinedClickable(onClick = onClick, onLongClick = onLongClick)
            .padding(vertical = 8.dp),
    ) {
        if (app.icon != null) {
            Image(
                bitmap = app.icon, contentDescription = app.label,
                modifier = Modifier.size(52.dp),
            )
        } else {
            Box(Modifier.size(52.dp), contentAlignment = Alignment.Center) {
                Text(app.label.take(1), color = Color.White, fontSize = 24.sp)
            }
        }
        Spacer(Modifier.height(6.dp))
        Text(
            app.label, color = Color.White, fontSize = 12.sp,
            maxLines = 1, overflow = TextOverflow.Ellipsis,
            textAlign = TextAlign.Center,
        )
    }
}

@Composable
fun SignInOverlay(
    theme: FleetTheme,
    glass: Color,
    radius: androidx.compose.ui.unit.Dp,
    onClose: () -> Unit,
    onDone: (String) -> Unit,
) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var username by remember { mutableStateOf("rileyboughner") }
    var password by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var status by remember { mutableStateOf<String?>(null) }

    Box(
        modifier = Modifier.fillMaxSize().background(BG)
            .statusBarsPadding().navigationBarsPadding()
            .padding(horizontal = 24.dp),
        contentAlignment = Alignment.Center,
    ) {
        Column(
            modifier = Modifier.fillMaxWidth()
                .clip(RoundedCornerShape(radius)).background(glass)
                .border(1.dp, Color.White.copy(alpha = 0.08f),
                    RoundedCornerShape(radius))
                .padding(24.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Text("Fleet", color = Color.White, fontSize = 28.sp,
                fontWeight = FontWeight.Bold)
            Text(
                "One sign-in for Calendar, Todo, Inbox, Dashboard, " +
                    "Weave, Reel, Photos, Recipes, Forge, Goals. " +
                    "Password is used once and never stored.",
                color = MUTED, fontSize = 14.sp,
            )
            AuthField("Username", username, { username = it }, false, theme, radius)
            AuthField("Password", password, { password = it }, true, theme, radius)
            status?.let { Text(it, color = MUTED, fontSize = 13.sp) }
            Box(
                modifier = Modifier.fillMaxWidth()
                    .clip(RoundedCornerShape(999.dp))
                    .background(theme.accent)
                    .clickable(enabled = !busy) {
                        busy = true
                        status = "Signing in everywhere…"
                        scope.launch {
                            val results = Sso.signIn(ctx, username, password)
                            password = ""
                            busy = false
                            val ok = results.filterValues { it }.keys
                            val failed = results.filterValues { !it }.keys
                            status = "Signed in: ${ok.joinToString(", ")}" +
                                if (failed.isNotEmpty()) {
                                    "\nFailed: ${failed.joinToString(", ")}"
                                } else ""
                            if (ok.isNotEmpty()) {
                                delay(900)
                                onDone(username)
                            }
                        }
                    }
                    .padding(vertical = 14.dp),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    if (busy) "Signing in…" else "Sign in",
                    color = Color.Black, fontSize = 16.sp,
                    fontWeight = FontWeight.Bold,
                )
            }
        }
    }
}

@Composable
fun AuthField(
    label: String,
    value: String,
    onValue: (String) -> Unit,
    isPassword: Boolean,
    theme: FleetTheme,
    radius: androidx.compose.ui.unit.Dp,
) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(label, color = MUTED, fontSize = 13.sp)
        Box(
            modifier = Modifier.fillMaxWidth()
                .clip(RoundedCornerShape(radius))
                .background(Color.White.copy(alpha = 0.06f))
                .border(1.dp, Color.White.copy(alpha = 0.08f),
                    RoundedCornerShape(radius))
                .padding(horizontal = 16.dp, vertical = 14.dp),
        ) {
            BasicTextField(
                value = value,
                onValueChange = onValue,
                singleLine = true,
                textStyle = TextStyle(color = Color.White, fontSize = 16.sp),
                cursorBrush = SolidColor(theme.accent),
                visualTransformation = if (isPassword) {
                    androidx.compose.ui.text.input.PasswordVisualTransformation()
                } else {
                    androidx.compose.ui.text.input.VisualTransformation.None
                },
                modifier = Modifier.fillMaxWidth(),
            )
        }
    }
}

// ---------- Custom Home Assistant frontend ----------

private val HA_LIGHTS = listOf(
    "light.desk_light" to "Desk",
    "light.bedroom_main_light_1" to "Bedroom main",
    "light.main_lights" to "Main lights",
    "light.living_room_lamp" to "Living room lamp",
    "light.living_room_floor_lamp" to "Christmas tree",
    "light.salt_lamp_plug" to "Salt lamp",
    "switch.guitar_light" to "Living room floor lamp",
)

private val HA_SCENES = listOf(
    "scene.living_room_normal", "scene.living_room_movie",
    "scene.living_room_bright", "scene.living_room_red_moody",
    "scene.chill_vibes", "scene.bedroom_normal", "scene.bedroom_relax",
    "scene.bedroom_sleep", "scene.bedroom_night_red",
    "scene.bedroom_cozy", "scene.bedroom_reading",
)

private val HA_AUTOMATIONS = listOf(
    "automation.heater_day_64_when_home",
    "automation.heater_night_64_when_home",
    "automation.heater_away_60",
    "automation.lights_red_at_8_pm_and_9_pm",
    "automation.lights_off_when_i_leave",
    "automation.presence_living_room_lights",
    // Morning ramp intentionally excluded: disabled by Riley, stays off.
)

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun HaScreen(
    theme: FleetTheme,
    glass: Color,
    radius: androidx.compose.ui.unit.Dp,
) {
    val scope = rememberCoroutineScope()
    var states by remember { mutableStateOf<Map<String, HaEntity>>(emptyMap()) }
    var loaded by remember { mutableStateOf(false) }
    var refreshing by remember { mutableStateOf(false) }
    var refreshTick by remember { mutableStateOf(0) }

    LaunchedEffect(refreshTick) {
        while (true) {
            val fresh = Ha.states()
            if (fresh.isNotEmpty()) states = fresh
            loaded = true
            refreshing = false
            delay(15_000)
        }
    }

    fun act(block: suspend () -> HaEntity?) {
        scope.launch {
            val updated = block()
            if (updated != null) {
                states = states + (updated.id to updated)
            }
            val fresh = Ha.states()
            if (fresh.isNotEmpty()) states = fresh
        }
    }

    PullToRefreshBox(
        isRefreshing = refreshing,
        onRefresh = {
            refreshing = true
            refreshTick++
        },
        modifier = Modifier.fillMaxSize()
            .background(
                Brush.radialGradient(
                    colors = listOf(theme.accent.copy(alpha = 0.10f), Color.Transparent),
                    radius = 1400f,
                ),
            ),
    ) {
    LazyColumn(
        modifier = Modifier.fillMaxSize()
            .statusBarsPadding()
            .navigationBarsPadding()
            .padding(horizontal = 20.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Spacer(Modifier.height(36.dp))
            Text("Home", color = Color.White, fontSize = 34.sp,
                fontWeight = FontWeight.Bold)
            val person = states["person.rileyboughner"]?.state
            val occupancy = states[
                "binary_sensor.unk_manufacturer_unk_model_occupancy"
            ]?.state
            Text(
                listOfNotNull(
                    person?.let {
                        when (it) {
                            "home" -> "Home"
                            "not_home" -> "Away"
                            else -> it.replace('_', ' ')
                                .replaceFirstChar { c -> c.uppercase() }
                        }
                    },
                    occupancy?.let {
                        "Living room: " + if (it == "on") "occupied" else "empty"
                    },
                ).joinToString(" · ").ifBlank {
                    if (loaded) {
                        "Home Assistant unreachable" +
                            (Ha.lastError?.let { " — $it" } ?: "")
                    } else {
                        "Loading…"
                    }
                },
                color = MUTED, fontSize = 14.sp,
            )
        }

        // Thermostat
        states["climate.bedroom_thermostat"]?.let { climate ->
            item {
                GlanceCard(glass, radius, onClick = {}) {
                    Text("BEDROOM HEAT", color = theme.accent,
                        fontSize = 11.sp, fontWeight = FontWeight.Bold,
                        letterSpacing = 2.sp)
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            "${climate.attrs.optInt("current_temperature")}°",
                            color = Color.White, fontSize = 40.sp,
                            fontWeight = FontWeight.Light,
                        )
                        Spacer(Modifier.size(12.dp))
                        Column {
                            Text(
                                "Target ${climate.attrs.optInt("temperature")}° · " +
                                    climate.attrs.optString("hvac_action", climate.state),
                                color = MUTED, fontSize = 14.sp,
                            )
                            Text("64° home · 60° away", color = MUTED,
                                fontSize = 13.sp)
                        }
                        Spacer(Modifier.weight(1f))
                        TempButton("−", theme, glass, radius) {
                            act {
                                Ha.setTemp(
                                    climate.attrs.optInt("temperature") - 1,
                                )
                            }
                        }
                        Spacer(Modifier.size(8.dp))
                        TempButton("+", theme, glass, radius) {
                            act {
                                Ha.setTemp(
                                    climate.attrs.optInt("temperature") + 1,
                                )
                            }
                        }
                    }
                }
            }
        }

        item { GroupHeader("Lights", theme) }
        items(HA_LIGHTS, key = { it.first }) { (id, label) ->
            val entity = states[id]
            HaRow(
                label = label,
                stateText = when (entity?.state) {
                    "on" -> "On"
                    "off" -> "Off"
                    null -> "—"
                    else -> "Unavailable"
                },
                isOn = entity?.state == "on",
                enabled = entity != null &&
                    (entity.state == "on" || entity.state == "off"),
                theme = theme, glass = glass, radius = radius,
            ) {
                if (entity != null) act { Ha.toggle(entity) }
            }
        }

        // TV
        states["media_player.75_mini_led_un75m70hbfxza"]?.let { tv ->
            item { GroupHeader("TV", theme) }
            item {
                HaRow(
                    label = "75\" TV",
                    stateText = tv.state.replaceFirstChar { it.uppercase() },
                    isOn = tv.state != "off" && tv.state != "unavailable",
                    enabled = tv.state != "unavailable",
                    theme = theme, glass = glass, radius = radius,
                ) {
                    act { Ha.tvPower(tv.state == "off") }
                }
            }
        }

        item { GroupHeader("Scenes", theme) }
        item {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                HA_SCENES.chunked(2).forEach { pair ->
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        pair.forEach { id ->
                            val scene = states[id]
                            Box(
                                modifier = Modifier.weight(1f)
                                    .clip(RoundedCornerShape(radius))
                                    .background(glass)
                                    .border(
                                        1.dp,
                                        Color.White.copy(alpha = 0.08f),
                                        RoundedCornerShape(radius),
                                    )
                                    .clickable {
                                        if (scene != null) {
                                            act { Ha.scene(scene) }
                                        }
                                    }
                                    .padding(
                                        horizontal = 14.dp, vertical = 12.dp,
                                    ),
                            ) {
                                Text(
                                    scene?.name ?: id,
                                    color = Color.White, fontSize = 14.sp,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                        }
                        if (pair.size == 1) Spacer(Modifier.weight(1f))
                    }
                }
            }
        }

        item { GroupHeader("Automations", theme) }
        items(HA_AUTOMATIONS, key = { it }) { id ->
            val entity = states[id]
            HaRow(
                label = entity?.name ?: id,
                stateText = when (entity?.state) {
                    "on" -> "On"
                    "off" -> "Off"
                    null -> "—"
                    else -> "Unavailable"
                },
                isOn = entity?.state == "on",
                enabled = entity != null &&
                    (entity.state == "on" || entity.state == "off"),
                theme = theme, glass = glass, radius = radius,
            ) {
                if (entity != null) act { Ha.toggle(entity) }
            }
        }

        states["input_boolean.living_room_motion_detector"]?.let { motion ->
            item {
                HaRow(
                    label = "Living room motion detector",
                    stateText = if (motion.state == "on") "On" else "Off",
                    isOn = motion.state == "on",
                    enabled = true,
                    theme = theme, glass = glass, radius = radius,
                ) {
                    act { Ha.toggle(motion) }
                }
            }
        }

        item { Spacer(Modifier.height(36.dp)) }
    }
    }
}

@Composable
fun TempButton(
    label: String,
    theme: FleetTheme,
    glass: Color,
    radius: androidx.compose.ui.unit.Dp,
    onClick: () -> Unit,
) {
    Box(
        modifier = Modifier.size(44.dp)
            .clip(RoundedCornerShape(radius))
            .background(glass)
            .border(
                1.dp, theme.accent.copy(alpha = 0.5f),
                RoundedCornerShape(radius),
            )
            .clickable { onClick() },
        contentAlignment = Alignment.Center,
    ) {
        Text(label, color = theme.accent, fontSize = 22.sp,
            fontWeight = FontWeight.Bold)
    }
}

@Composable
fun HaRow(
    label: String,
    stateText: String,
    isOn: Boolean,
    enabled: Boolean,
    theme: FleetTheme,
    glass: Color,
    radius: androidx.compose.ui.unit.Dp,
    onToggle: () -> Unit,
) {
    Row(
        verticalAlignment = Alignment.CenterVertically,
        modifier = Modifier.fillMaxWidth()
            .alpha(if (enabled) 1f else 0.45f)
            .clip(RoundedCornerShape(radius)).background(glass)
            .border(1.dp, Color.White.copy(alpha = 0.08f),
                RoundedCornerShape(radius))
            .clickable(enabled = enabled) { onToggle() }
            .padding(horizontal = 18.dp, vertical = 14.dp),
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text(label, color = Color.White, fontSize = 16.sp,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(stateText, color = MUTED, fontSize = 13.sp)
        }
        // Toggle pill
        Box(
            modifier = Modifier.size(width = 52.dp, height = 30.dp)
                .clip(RoundedCornerShape(999.dp))
                .background(
                    when {
                        !enabled -> Color.White.copy(alpha = 0.06f)
                        isOn -> theme.accent
                        else -> Color.White.copy(alpha = 0.15f)
                    },
                )
                .padding(3.dp),
            contentAlignment = if (isOn) Alignment.CenterEnd
            else Alignment.CenterStart,
        ) {
            Box(
                modifier = Modifier.size(24.dp).clip(CircleShape)
                    .background(
                        when {
                            !enabled -> MUTED
                            isOn -> Color.Black
                            else -> Color.White
                        },
                    ),
            )
        }
    }
}

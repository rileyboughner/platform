package dev.rileyboughner.warp

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.media.MediaMetadata
import android.media.session.MediaSessionManager
import android.media.session.PlaybackState
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.gestures.detectVerticalDragGestures
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter

private val BG = Color(0xFF121212)
private val MUTED = Color(0xFFA7A7A7)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent { WarpApp() }
    }
}

data class NowPlaying(val title: String, val artist: String?, val pkg: String)

fun readNowPlaying(ctx: Context): NowPlaying? {
    return try {
        val manager = ctx.getSystemService(MediaSessionManager::class.java)
        val component = ComponentName(ctx, NowPlayingListener::class.java)
        val sessions = manager.getActiveSessions(component)
        val active = sessions.firstOrNull {
            it.playbackState?.state == PlaybackState.STATE_PLAYING
        } ?: sessions.firstOrNull()
        val meta = active?.metadata ?: return null
        val title = meta.getString(MediaMetadata.METADATA_KEY_TITLE) ?: return null
        NowPlaying(
            title = title,
            artist = meta.getString(MediaMetadata.METADATA_KEY_ARTIST),
            pkg = active.packageName,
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

@Composable
fun WarpApp() {
    val ctx = LocalContext.current
    var theme by remember { mutableStateOf(FleetTheme()) }
    var apps by remember { mutableStateOf<List<AppEntry>>(emptyList()) }
    var glance by remember { mutableStateOf(Glance()) }
    var drawerOpen by remember { mutableStateOf(false) }
    var query by remember { mutableStateOf("") }
    var nowPlaying by remember { mutableStateOf<NowPlaying?>(null) }
    var tick by remember { mutableStateOf(0) }

    val prefs = remember { ctx.getSharedPreferences("warp", Context.MODE_PRIVATE) }
    var dock by remember {
        mutableStateOf(
            prefs.getString("dock", "")!!.split(",").filter { it.isNotBlank() },
        )
    }

    LaunchedEffect(Unit) {
        apps = Fleet.loadApps(ctx)
    }
    LaunchedEffect(Unit) {
        while (true) {
            theme = Fleet.fetchTheme(ctx)
            glance = Fleet.fetchGlance()
            nowPlaying = readNowPlaying(ctx)
            delay(60_000)
        }
    }
    LaunchedEffect(Unit) {
        while (true) {
            delay(10_000)
            tick++
            nowPlaying = readNowPlaying(ctx)
        }
    }

    BackHandler(enabled = drawerOpen) {
        drawerOpen = false
        query = ""
    }

    val radius = theme.radius.coerceIn(0, 24).dp
    val glass = Color.White.copy(alpha = theme.glass.coerceIn(0.03f, 0.3f))

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(
                Brush.radialGradient(
                    colors = listOf(
                        theme.accent.copy(alpha = 0.10f),
                        BG,
                    ),
                    radius = 1400f,
                ),
            ),
    ) {
        HomeScreen(
            theme = theme,
            glass = glass,
            radius = radius,
            glance = glance,
            nowPlaying = nowPlaying,
            apps = apps,
            dock = dock,
            tick = tick,
            onOpenDrawer = { drawerOpen = true },
            onSwipeDown = { expandNotifications(ctx) },
        )

        AnimatedVisibility(
            visible = drawerOpen,
            enter = slideInVertically(initialOffsetY = { it }) + fadeIn(),
            exit = slideOutVertically(targetOffsetY = { it }) + fadeOut(),
        ) {
            Drawer(
                theme = theme,
                glass = glass,
                radius = radius,
                apps = apps,
                query = query,
                onQuery = { query = it },
                onLaunch = { app ->
                    drawerOpen = false
                    query = ""
                    Fleet.launchApp(ctx, app.packageName)
                },
                onPin = { app ->
                    val next = (dock.filter { it != app.packageName } +
                        app.packageName).takeLast(4)
                    dock = next
                    prefs.edit().putString("dock", next.joinToString(",")).apply()
                },
            )
        }
    }
}

@Composable
fun HomeScreen(
    theme: FleetTheme,
    glass: Color,
    radius: androidx.compose.ui.unit.Dp,
    glance: Glance,
    nowPlaying: NowPlaying?,
    apps: List<AppEntry>,
    dock: List<String>,
    tick: Int,
    onOpenDrawer: () -> Unit,
    onSwipeDown: () -> Unit,
) {
    val ctx = LocalContext.current
    val now = remember(tick) { LocalDateTime.now() }
    var dragTotal by remember { mutableStateOf(0f) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .statusBarsPadding()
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
            color = MUTED,
            fontSize = 15.sp,
        )
        Text(
            text = now.format(DateTimeFormatter.ofPattern("h:mm")),
            color = Color.White,
            fontSize = 76.sp,
            fontWeight = FontWeight.Light,
        )

        Spacer(Modifier.height(20.dp))

        // Next event glance
        if (glance.nextEventTitle != null) {
            GlanceCard(glass, radius, onClick = {
                Fleet.launchFleet(
                    ctx,
                    FLEET_APPS.first { it.name == "Calendar" },
                    apps,
                )
            }) {
                Text("NEXT", color = theme.accent, fontSize = 11.sp,
                    fontWeight = FontWeight.Bold, letterSpacing = 2.sp)
                Text(
                    glance.nextEventTitle,
                    color = Color.White, fontSize = 17.sp,
                    fontWeight = FontWeight.Medium,
                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
                glance.nextEventWhen?.let {
                    Text(it, color = MUTED, fontSize = 13.sp)
                }
            }
            Spacer(Modifier.height(12.dp))
        }

        // Tasks glance
        if (glance.loaded) {
            GlanceCard(glass, radius, onClick = {
                Fleet.launchFleet(
                    ctx,
                    FLEET_APPS.first { it.name == "Tasks" },
                    apps,
                )
            }) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("TASKS", color = theme.accent, fontSize = 11.sp,
                        fontWeight = FontWeight.Bold, letterSpacing = 2.sp)
                    Spacer(Modifier.weight(1f))
                    Text(
                        "${glance.openTasks} open",
                        color = MUTED, fontSize = 13.sp,
                    )
                }
                if (glance.topTasks.isEmpty()) {
                    Text("All clear", color = Color.White, fontSize = 15.sp)
                } else {
                    glance.topTasks.forEach { task ->
                        Text(
                            "·  $task",
                            color = Color.White, fontSize = 15.sp,
                            maxLines = 1, overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
            }
            Spacer(Modifier.height(12.dp))
        }

        // Now playing glance
        if (nowPlaying != null) {
            GlanceCard(glass, radius, onClick = {
                if (!Fleet.launchApp(ctx, nowPlaying.pkg)) {
                    Fleet.launchFleet(
                        ctx,
                        FLEET_APPS.first { it.name == "Weave" },
                        apps,
                    )
                }
            }) {
                Text("NOW PLAYING", color = theme.accent, fontSize = 11.sp,
                    fontWeight = FontWeight.Bold, letterSpacing = 2.sp)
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
            Spacer(Modifier.height(12.dp))
        }

        Spacer(Modifier.weight(1f))

        // Fleet apps row
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .horizontalScroll(rememberScrollState()),
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            FLEET_APPS.forEach { app ->
                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    modifier = Modifier
                        .clip(RoundedCornerShape(radius))
                        .background(glass)
                        .border(
                            1.dp, Color.White.copy(alpha = 0.08f),
                            RoundedCornerShape(radius),
                        )
                        .clickable { Fleet.launchFleet(ctx, app, apps) }
                        .padding(horizontal = 16.dp, vertical = 12.dp),
                ) {
                    Text(
                        app.name.take(1),
                        color = theme.accent,
                        fontSize = 20.sp,
                        fontWeight = FontWeight.Bold,
                    )
                    Text(app.name, color = Color.White, fontSize = 12.sp)
                }
            }
        }

        Spacer(Modifier.height(14.dp))

        // Search pill opens drawer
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
            Text("Search apps", color = MUTED, fontSize = 15.sp)
        }

        Spacer(Modifier.height(14.dp))

        // Dock
        val dockApps = dock.mapNotNull { pkg ->
            apps.firstOrNull { it.packageName == pkg }
        }.ifEmpty {
            listOf("Phone", "Messages", "Camera", "Chrome").mapNotNull { name ->
                apps.firstOrNull { it.label.equals(name, ignoreCase = true) }
            }
        }
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(radius))
                .background(glass)
                .border(1.dp, Color.White.copy(alpha = 0.08f),
                    RoundedCornerShape(radius))
                .padding(vertical = 10.dp),
            horizontalArrangement = Arrangement.SpaceEvenly,
        ) {
            dockApps.take(4).forEach { app ->
                AppIcon(app, 52.dp) { Fleet.launchApp(ctx, app.packageName) }
            }
        }
        Spacer(Modifier.height(28.dp))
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
        modifier = Modifier
            .size(size)
            .clickable { onClick() },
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
    onPin: (AppEntry) -> Unit,
) {
    val ctx = LocalContext.current
    val keyboard = LocalSoftwareKeyboardController.current
    val focus = remember { FocusRequester() }
    LaunchedEffect(Unit) { focus.requestFocus() }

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
            .background(BG.copy(alpha = 0.97f))
            .statusBarsPadding()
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
                Text("Search apps", color = MUTED, fontSize = 16.sp)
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
                    },
                ),
                modifier = Modifier
                    .fillMaxWidth()
                    .focusRequester(focus),
            )
        }
        Spacer(Modifier.height(10.dp))
        Text(
            "Long-press an app to pin it to the dock",
            color = MUTED, fontSize = 12.sp,
        )
        Spacer(Modifier.height(8.dp))

        LazyVerticalGrid(
            columns = GridCells.Fixed(4),
            modifier = Modifier.fillMaxSize(),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            items(filtered, key = { it.packageName }) { app ->
                Column(
                    horizontalAlignment = Alignment.CenterHorizontally,
                    modifier = Modifier
                        .clip(RoundedCornerShape(radius))
                        .combinedClickable(
                            onClick = {
                                keyboard?.hide()
                                onLaunch(app)
                            },
                            onLongClick = { onPin(app) },
                        )
                        .padding(vertical = 8.dp),
                ) {
                    if (app.icon != null) {
                        Image(
                            bitmap = app.icon,
                            contentDescription = app.label,
                            modifier = Modifier.size(52.dp),
                        )
                    } else {
                        Box(
                            Modifier.size(52.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(app.label.take(1), color = Color.White,
                                fontSize = 24.sp)
                        }
                    }
                    Spacer(Modifier.height(6.dp))
                    Text(
                        app.label,
                        color = Color.White,
                        fontSize = 12.sp,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        textAlign = TextAlign.Center,
                    )
                }
            }
        }
    }
}

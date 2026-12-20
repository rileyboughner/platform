package dev.rileyboughner.warp

import android.webkit.CookieManager
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TimePicker
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.material3.rememberTimePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.concurrent.TimeUnit

/**
 * Native Calendar / Todo / Inbox pages. WebView embedding of the
 * standalone calendar./tasks./inbox. shells painted their chrome but
 * never their body on Riley's Pixel (two fix attempts, Dec 20 2026),
 * and edge-swipe paging made swiping worse. Native pages like the HA
 * page: same fleet glass/accent/radius, real data, normal pager swipe.
 */

private val PAGE_BG = Color(0xFF121212)
private val PAGE_MUTED = Color(0xFFA7A7A7)

@Composable
private fun PageShell(
    theme: FleetTheme,
    title: String,
    subtitle: String?,
    actionLabel: String? = null,
    onAction: () -> Unit = {},
    content: @Composable () -> Unit,
) {
    Column(
        modifier = Modifier.fillMaxSize()
            .background(
                Brush.radialGradient(
                    colors = listOf(theme.accent.copy(alpha = 0.10f), PAGE_BG),
                    radius = 1400f,
                ),
            )
            .statusBarsPadding()
            .navigationBarsPadding()
            .padding(horizontal = 20.dp),
    ) {
        Spacer(Modifier.height(36.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(
                    title, color = Color.White, fontSize = 34.sp,
                    fontWeight = FontWeight.Bold,
                )
                if (subtitle != null) {
                    Text(subtitle, color = PAGE_MUTED, fontSize = 14.sp)
                }
            }
            if (actionLabel != null) {
                Text(
                    actionLabel, color = theme.accent, fontSize = 26.sp,
                    fontWeight = FontWeight.Bold,
                    modifier = Modifier
                        .clip(CircleShape)
                        .clickable { onAction() }
                        .padding(horizontal = 14.dp, vertical = 4.dp),
                )
            }
        }
        Spacer(Modifier.height(14.dp))
        content()
    }
}

/** Swipe-down-to-refresh (Riley: no refresh buttons). */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun PullRefresh(
    refreshing: Boolean,
    onRefresh: () -> Unit,
    modifier: Modifier = Modifier,
    content: @Composable () -> Unit,
) {
    PullToRefreshBox(
        isRefreshing = refreshing,
        onRefresh = onRefresh,
        modifier = modifier,
    ) {
        content()
    }
}

@Composable
private fun FormField(
    label: String,
    value: String,
    onValue: (String) -> Unit,
    theme: FleetTheme,
    glass: Color,
    radius: Dp,
    singleLine: Boolean = true,
    minLines: Int = 1,
) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(label, color = PAGE_MUTED, fontSize = 13.sp)
        Box(
            modifier = Modifier.fillMaxWidth()
                .clip(RoundedCornerShape(radius))
                .background(glass)
                .border(
                    1.dp, Color.White.copy(alpha = 0.08f),
                    RoundedCornerShape(radius),
                )
                .padding(horizontal = 16.dp, vertical = 14.dp),
        ) {
            BasicTextField(
                value = value,
                onValueChange = onValue,
                singleLine = singleLine,
                minLines = minLines,
                textStyle = TextStyle(color = Color.White, fontSize = 16.sp),
                cursorBrush = SolidColor(theme.accent),
                modifier = Modifier.fillMaxWidth(),
            )
        }
    }
}

@Composable
private fun ChoiceChip(
    label: String,
    selected: Boolean,
    theme: FleetTheme,
    glass: Color,
    radius: Dp,
    onClick: () -> Unit,
) {
    Box(
        modifier = Modifier
            .clip(RoundedCornerShape(radius))
            .background(if (selected) theme.accent else glass)
            .border(
                1.dp, Color.White.copy(alpha = 0.08f),
                RoundedCornerShape(radius),
            )
            .clickable { onClick() }
            .padding(horizontal = 14.dp, vertical = 9.dp),
    ) {
        Text(
            label,
            color = if (selected) Color.Black else Color.White,
            fontSize = 14.sp,
            fontWeight = FontWeight.Bold,
        )
    }
}

@Composable
private fun PrimaryButton(
    label: String,
    enabled: Boolean,
    theme: FleetTheme,
    onClick: () -> Unit,
) {
    Box(
        modifier = Modifier.fillMaxWidth()
            .clip(RoundedCornerShape(999.dp))
            .background(
                if (enabled) theme.accent
                else theme.accent.copy(alpha = 0.35f),
            )
            .clickable(enabled = enabled) { onClick() }
            .padding(vertical = 15.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            label, color = Color.Black, fontSize = 16.sp,
            fontWeight = FontWeight.Bold,
        )
    }
}

@Composable
private fun PageMessage(text: String) {
    Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        Text(text, color = PAGE_MUTED, fontSize = 15.sp)
    }
}

private fun dayLabel(date: LocalDate): String {
    val today = LocalDate.now()
    return when (date) {
        today -> "Today"
        today.plusDays(1) -> "Tomorrow"
        else -> date.format(DateTimeFormatter.ofPattern("EEEE, MMMM d"))
    }
}

// ---------------- Calendar (native agenda) ----------------

@Composable
fun CalendarScreen(theme: FleetTheme, glass: Color, radius: Dp) {
    var events by remember { mutableStateOf<List<Fleet.WarpEvent>?>(null) }
    var failed by remember { mutableStateOf(false) }
    var refreshTick by remember { mutableStateOf(0) }
    var refreshing by remember { mutableStateOf(false) }
    var showForm by remember { mutableStateOf(false) }

    LaunchedEffect(refreshTick) {
        while (true) {
            val fresh = Fleet.fetchEvents()
            if (fresh != null) {
                events = fresh
                failed = false
            } else if (events == null) {
                failed = true
            }
            refreshing = false
            delay(120_000)
        }
    }

    val zone = ZoneId.systemDefault()
    val grouped = remember(events) {
        (events ?: emptyList()).groupBy {
            it.start.atZone(zone).toLocalDate()
        }.toSortedMap()
    }

    if (showForm) {
        PageShell(theme = theme, title = "New event", subtitle = null) {
            EventForm(
                theme = theme, glass = glass, radius = radius,
                onCancel = { showForm = false },
                onSaved = {
                    showForm = false
                    refreshing = true
                    refreshTick++
                },
            )
        }
        return
    }

    PageShell(
        theme = theme, title = "Calendar",
        subtitle = LocalDate.now()
            .format(DateTimeFormatter.ofPattern("EEEE, MMMM d")),
        actionLabel = "+",
        onAction = { showForm = true },
    ) {
        PullRefresh(
            refreshing = refreshing,
            onRefresh = {
                refreshing = true
                refreshTick++
            },
            modifier = Modifier.fillMaxSize(),
        ) {
            LazyColumn(
                modifier = Modifier.fillMaxSize(),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                when {
                    events == null && failed -> item {
                        Box(
                            Modifier.fillMaxWidth().height(420.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(
                                "Calendar unreachable — pull down to retry" +
                                    (Fleet.lastError?.let { "\n$it" } ?: ""),
                                color = PAGE_MUTED, fontSize = 15.sp,
                            )
                        }
                    }
                    events == null -> item {
                        Box(
                            Modifier.fillMaxWidth().height(420.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(
                                "Loading…", color = PAGE_MUTED,
                                fontSize = 15.sp,
                            )
                        }
                    }
                    grouped.isEmpty() -> item {
                        Box(
                            Modifier.fillMaxWidth().height(420.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            Text(
                                "Nothing in the next 60 days",
                                color = PAGE_MUTED, fontSize = 15.sp,
                            )
                        }
                    }
                    else -> grouped.forEach { (date, dayEvents) ->
                        item(key = "d-$date") {
                            GroupHeader(dayLabel(date), theme)
                        }
                        items(dayEvents, key = {
                            it.title + it.start.epochSecond
                        }) { event ->
                            GlanceCard(glass, radius, onClick = {}) {
                                Row(verticalAlignment = Alignment.Top) {
                                    Column(Modifier.width(76.dp)) {
                                        Text(
                                            if (event.allDay) {
                                                "All day"
                                            } else {
                                                event.start.atZone(zone)
                                                    .format(
                                                        DateTimeFormatter
                                                            .ofPattern(
                                                                "h:mm a",
                                                            ),
                                                    )
                                            },
                                            color = theme.accent,
                                            fontSize = 13.sp,
                                            fontWeight = FontWeight.Bold,
                                        )
                                        if (!event.allDay &&
                                            event.end != null
                                        ) {
                                            Text(
                                                event.end.atZone(zone).format(
                                                    DateTimeFormatter
                                                        .ofPattern("h:mm a"),
                                                ),
                                                color = PAGE_MUTED,
                                                fontSize = 12.sp,
                                            )
                                        }
                                    }
                                    Column(Modifier.weight(1f)) {
                                        Text(
                                            event.title, color = Color.White,
                                            fontSize = 16.sp,
                                            fontWeight = FontWeight.Medium,
                                        )
                                        val sub = listOfNotNull(
                                            event.category,
                                            event.location,
                                        ).joinToString(" · ")
                                        if (sub.isNotBlank()) {
                                            Text(
                                                sub, color = PAGE_MUTED,
                                                fontSize = 13.sp,
                                                maxLines = 1,
                                                overflow =
                                                    TextOverflow.Ellipsis,
                                            )
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                item { Spacer(Modifier.height(28.dp)) }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun EventForm(
    theme: FleetTheme,
    glass: Color,
    radius: Dp,
    onCancel: () -> Unit,
    onSaved: () -> Unit,
) {
    val scope = rememberCoroutineScope()
    var title by remember { mutableStateOf("") }
    var location by remember { mutableStateOf("") }
    var calendars by remember { mutableStateOf<List<String>>(emptyList()) }
    var calendar by remember { mutableStateOf<String?>(null) }
    var date by remember { mutableStateOf(LocalDate.now()) }
    val nextHour = remember {
        LocalTime.now().plusHours(1).withMinute(0).withSecond(0)
    }
    var start by remember { mutableStateOf(nextHour) }
    var end by remember { mutableStateOf(nextHour.plusHours(1)) }
    var allDay by remember { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }
    var pickDate by remember { mutableStateOf(false) }
    var pickStart by remember { mutableStateOf(false) }
    var pickEnd by remember { mutableStateOf(false) }

    LaunchedEffect(Unit) {
        calendars = Fleet.calendarNames()
        if (calendar == null) calendar = calendars.firstOrNull()
    }

    val timeFmt = DateTimeFormatter.ofPattern("h:mm a")
    Column(
        modifier = Modifier.fillMaxSize()
            .verticalScroll(rememberScrollState()),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        FormField("Title", title, { title = it }, theme, glass, radius)
        if (calendars.isNotEmpty()) {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("Calendar", color = PAGE_MUTED, fontSize = 13.sp)
                Row(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    modifier = Modifier.fillMaxWidth()
                        .verticalScroll(rememberScrollState()),
                ) {
                    calendars.take(4).forEach { name ->
                        ChoiceChip(
                            name, calendar == name, theme, glass, radius,
                        ) { calendar = name }
                    }
                }
                if (calendars.size > 4) {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        calendars.drop(4).forEach { name ->
                            ChoiceChip(
                                name, calendar == name, theme, glass, radius,
                            ) { calendar = name }
                        }
                    }
                }
            }
        }
        Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text("Date", color = PAGE_MUTED, fontSize = 13.sp)
            ChoiceChip(
                date.format(
                    DateTimeFormatter.ofPattern("EEEE, MMMM d, yyyy"),
                ),
                false, theme, glass, radius,
            ) { pickDate = true }
        }
        Row(
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            ChoiceChip(
                if (allDay) "All day" else "Timed",
                allDay, theme, glass, radius,
            ) { allDay = !allDay }
            if (!allDay) {
                ChoiceChip(
                    start.format(timeFmt), false, theme, glass, radius,
                ) { pickStart = true }
                Text("→", color = PAGE_MUTED, fontSize = 15.sp)
                ChoiceChip(
                    end.format(timeFmt), false, theme, glass, radius,
                ) { pickEnd = true }
            }
        }
        FormField(
            "Location (optional)", location, { location = it },
            theme, glass, radius,
        )
        error?.let {
            Text(it, color = Color(0xFFFF5C5C), fontSize = 14.sp)
        }
        PrimaryButton(
            if (busy) "Saving…" else "Add event",
            enabled = title.isNotBlank() && !busy,
            theme = theme,
        ) {
            busy = true
            error = null
            scope.launch {
                val ok = Fleet.addEvent(
                    title = title.trim(),
                    calendarName = calendar,
                    date = date,
                    start = if (allDay) null else start,
                    end = if (allDay) null else end,
                    location = location.trim().ifBlank { null },
                )
                busy = false
                if (ok) onSaved()
                else error = "Could not save — check connection, retry"
            }
        }
        Text(
            "Cancel", color = PAGE_MUTED, fontSize = 15.sp,
            modifier = Modifier.clickable { onCancel() }
                .padding(vertical = 6.dp),
        )
        Spacer(Modifier.height(28.dp))
    }

    if (pickDate) {
        val state = rememberDatePickerState(
            initialSelectedDateMillis = date
                .atStartOfDay(ZoneId.of("UTC")).toInstant().toEpochMilli(),
        )
        DatePickerDialog(
            onDismissRequest = { pickDate = false },
            confirmButton = {
                TextButton(onClick = {
                    state.selectedDateMillis?.let { ms ->
                        date = Instant.ofEpochMilli(ms)
                            .atZone(ZoneId.of("UTC")).toLocalDate()
                    }
                    pickDate = false
                }) { Text("OK") }
            },
            dismissButton = {
                TextButton(onClick = { pickDate = false }) {
                    Text("Cancel")
                }
            },
        ) {
            DatePicker(state = state)
        }
    }
    if (pickStart || pickEnd) {
        val initial = if (pickStart) start else end
        val state = rememberTimePickerState(
            initialHour = initial.hour,
            initialMinute = initial.minute,
            is24Hour = false,
        )
        AlertDialog(
            onDismissRequest = {
                pickStart = false
                pickEnd = false
            },
            confirmButton = {
                TextButton(onClick = {
                    val picked = LocalTime.of(state.hour, state.minute)
                    if (pickStart) {
                        start = picked
                        if (!end.isAfter(picked)) {
                            end = picked.plusHours(1)
                        }
                    } else {
                        end = picked
                    }
                    pickStart = false
                    pickEnd = false
                }) { Text("OK") }
            },
            dismissButton = {
                TextButton(onClick = {
                    pickStart = false
                    pickEnd = false
                }) { Text("Cancel") }
            },
            text = { TimePicker(state = state) },
        )
    }
}

// ---------------- Todo (native) ----------------

@Composable
fun TodoScreen(theme: FleetTheme, glass: Color, radius: Dp) {
    val scope = rememberCoroutineScope()
    var tasks by remember { mutableStateOf<List<Fleet.WarpTask>?>(null) }
    var failed by remember { mutableStateOf(false) }
    var refreshTick by remember { mutableStateOf(0) }
    var newTitle by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var refreshing by remember { mutableStateOf(false) }

    LaunchedEffect(refreshTick) {
        while (true) {
            val fresh = Fleet.fetchTasks()
            if (fresh != null) {
                tasks = fresh
                failed = false
            } else if (tasks == null) {
                failed = true
            }
            refreshing = false
            delay(120_000)
        }
    }

    val zone = ZoneId.systemDefault()
    val today = LocalDate.now(zone)
    fun groupOf(task: Fleet.WarpTask): String {
        val due = task.due?.atZone(zone)?.toLocalDate() ?: return "No date"
        return when {
            due.isBefore(today) -> "Overdue"
            due == today -> "Today"
            else -> "Upcoming"
        }
    }
    val order = listOf("Overdue", "Today", "Upcoming", "No date")
    val grouped = remember(tasks) {
        (tasks ?: emptyList()).groupBy { groupOf(it) }
    }

    PageShell(
        theme = theme, title = "Todo",
        subtitle = tasks?.let { "${it.size} open" },
    ) {
        Column(Modifier.fillMaxSize()) {
            PullRefresh(
                refreshing = refreshing,
                onRefresh = {
                    refreshing = true
                    refreshTick++
                },
                modifier = Modifier.weight(1f).fillMaxWidth(),
            ) {
            Box(Modifier.fillMaxSize()) {
                when {
                    tasks == null && failed ->
                        PageMessage(
                            "Tasks unreachable — pull down to retry" +
                                (Fleet.lastError?.let { "\n$it" } ?: ""),
                        )
                    tasks == null -> PageMessage("Loading…")
                    tasks!!.isEmpty() -> PageMessage("All clear")
                    else -> LazyColumn(
                        modifier = Modifier.fillMaxSize(),
                        verticalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        order.forEach { group ->
                            val groupTasks = grouped[group]
                                ?: return@forEach
                            item(key = "g-$group") {
                                GroupHeader(
                                    "$group · ${groupTasks.size}", theme,
                                )
                            }
                            items(groupTasks, key = { it.href }) { task ->
                                GlanceCard(glass, radius, onClick = {}) {
                                    Row(
                                        verticalAlignment =
                                            Alignment.CenterVertically,
                                    ) {
                                        Box(
                                            modifier = Modifier.size(26.dp)
                                                .clip(CircleShape)
                                                .border(
                                                    2.dp,
                                                    theme.accent.copy(
                                                        alpha = 0.7f,
                                                    ),
                                                    CircleShape,
                                                )
                                                .clickable(enabled = !busy) {
                                                    busy = true
                                                    tasks = tasks?.filter {
                                                        it.href != task.href
                                                    }
                                                    scope.launch {
                                                        val ok = Fleet
                                                            .completeTask(task)
                                                        busy = false
                                                        if (!ok) refreshTick++
                                                    }
                                                },
                                        )
                                        Spacer(Modifier.width(12.dp))
                                        Column(Modifier.weight(1f)) {
                                            Text(
                                                task.title,
                                                color = Color.White,
                                                fontSize = 16.sp,
                                                fontWeight =
                                                    FontWeight.Medium,
                                            )
                                            val dueText = task.due?.let {
                                                val d = it.atZone(zone)
                                                    .toLocalDate()
                                                when {
                                                    d.isBefore(today) ->
                                                        "Due " + d.format(
                                                            DateTimeFormatter
                                                                .ofPattern(
                                                                    "MMM d",
                                                                ),
                                                        )
                                                    d == today -> "Due today"
                                                    d == today.plusDays(1) ->
                                                        "Due tomorrow"
                                                    else -> "Due " + d.format(
                                                        DateTimeFormatter
                                                            .ofPattern(
                                                                "EEE MMM d",
                                                            ),
                                                    )
                                                }
                                            }
                                            val sub = listOfNotNull(
                                                dueText, task.category,
                                            ).joinToString(" · ")
                                            if (sub.isNotBlank()) {
                                                Text(
                                                    sub,
                                                    color = if (
                                                        group == "Overdue"
                                                    ) {
                                                        Color(0xFFFF5C5C)
                                                    } else {
                                                        PAGE_MUTED
                                                    },
                                                    fontSize = 13.sp,
                                                )
                                            }
                                        }
                                        if (task.priority in 1..3) {
                                            Text(
                                                "!", color = theme.accent,
                                                fontSize = 18.sp,
                                                fontWeight = FontWeight.Bold,
                                            )
                                        }
                                    }
                                }
                            }
                        }
                        item { Spacer(Modifier.height(16.dp)) }
                    }
                }
            }
            }
            Spacer(Modifier.height(10.dp))
            // Add task
            Row(
                modifier = Modifier.fillMaxWidth()
                    .clip(RoundedCornerShape(999.dp))
                    .background(glass)
                    .border(
                        1.dp, Color.White.copy(alpha = 0.08f),
                        RoundedCornerShape(999.dp),
                    )
                    .padding(horizontal = 18.dp, vertical = 13.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(Modifier.weight(1f)) {
                    if (newTitle.isEmpty()) {
                        Text(
                            "Add a task…", color = PAGE_MUTED,
                            fontSize = 15.sp,
                        )
                    }
                    BasicTextField(
                        value = newTitle,
                        onValueChange = { newTitle = it },
                        singleLine = true,
                        textStyle = TextStyle(
                            color = Color.White, fontSize = 15.sp,
                        ),
                        cursorBrush = SolidColor(theme.accent),
                        keyboardOptions = KeyboardOptions(
                            imeAction = ImeAction.Done,
                        ),
                        keyboardActions = KeyboardActions(
                            onDone = {
                                val title = newTitle.trim()
                                if (title.isNotEmpty() && !busy) {
                                    busy = true
                                    newTitle = ""
                                    scope.launch {
                                        Fleet.addTask(title)
                                        busy = false
                                        refreshTick++
                                    }
                                }
                            },
                        ),
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
                Text(
                    "Add", color = theme.accent, fontSize = 15.sp,
                    fontWeight = FontWeight.Bold,
                    modifier = Modifier.clickable(enabled = !busy) {
                        val title = newTitle.trim()
                        if (title.isNotEmpty()) {
                            busy = true
                            newTitle = ""
                            scope.launch {
                                Fleet.addTask(title)
                                busy = false
                                refreshTick++
                            }
                        }
                    }.padding(start = 12.dp),
                )
            }
            Spacer(Modifier.height(18.dp))
        }
    }
}

// ---------------- Inbox (native, Mail API + SSO cookie) ----------------

private data class MailItem(
    val id: Long,
    val subject: String,
    val from: String,
    val snippet: String,
    val dateTs: Long,
    val unread: Boolean,
)

private object MailApi {
    private const val ORIGIN = "https://inbox.rileyboughner.dev"
    private val http = OkHttpClient.Builder()
        .connectTimeout(6, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .build()

    private fun request(path: String): Request.Builder {
        val builder = Request.Builder().url(ORIGIN + path)
        CookieManager.getInstance().getCookie(ORIGIN)?.let {
            builder.header("Cookie", it)
        }
        return builder
    }

    /** Null = unreachable or signed out. */
    suspend fun messages(): List<MailItem>? = withContext(Dispatchers.IO) {
        try {
            http.newCall(
                request("/api/messages?folder=unified&limit=50").build(),
            ).execute().use { resp ->
                if (!resp.isSuccessful) return@withContext null
                val items = JSONObject(resp.body?.string() ?: "")
                    .optJSONArray("items") ?: return@withContext null
                (0 until items.length()).map { i ->
                    val o = items.getJSONObject(i)
                    MailItem(
                        id = o.optLong("id"),
                        subject = o.optString("subject")
                            .ifBlank { "(no subject)" },
                        from = o.optString("from_name")
                            .ifBlank { o.optString("from_addr") },
                        snippet = o.optString("snippet"),
                        dateTs = o.optLong("date_ts"),
                        unread = o.optBoolean("unread"),
                    )
                }
            }
        } catch (e: Exception) {
            null
        }
    }

    suspend fun body(id: Long): String? = withContext(Dispatchers.IO) {
        try {
            http.newCall(request("/api/messages/$id").build())
                .execute().use { resp ->
                    if (!resp.isSuccessful) return@withContext null
                    JSONObject(resp.body?.string() ?: "")
                        .optString("body_text")
                        .ifBlank { "(no text body)" }
                }
        } catch (e: Exception) {
            null
        }
    }

    data class Account(val id: Long, val email: String, val connected: Boolean)

    suspend fun accounts(): List<Account> = withContext(Dispatchers.IO) {
        try {
            http.newCall(request("/api/accounts").build()).execute()
                .use { resp ->
                    if (!resp.isSuccessful) return@withContext emptyList()
                    val items = JSONObject(resp.body?.string() ?: "")
                        .optJSONArray("accounts")
                        ?: return@withContext emptyList()
                    (0 until items.length()).map { i ->
                        val o = items.getJSONObject(i)
                        Account(
                            id = o.optLong("id"),
                            email = o.optString("email"),
                            connected = o.optBoolean("connected"),
                        )
                    }
                }
        } catch (e: Exception) {
            emptyList()
        }
    }

    /** Returns null on success, error text on failure. */
    suspend fun send(
        accountId: Long, to: String, subject: String, body: String,
    ): String? = withContext(Dispatchers.IO) {
        try {
            val form = MultipartBody.Builder()
                .setType(MultipartBody.FORM)
                .addFormDataPart("account_id", accountId.toString())
                .addFormDataPart("to", to)
                .addFormDataPart("subject", subject)
                .addFormDataPart("body", body)
                .build()
            http.newCall(request("/api/send").post(form).build())
                .execute().use { resp ->
                    if (resp.isSuccessful) {
                        null
                    } else {
                        val text = resp.body?.string() ?: ""
                        try {
                            JSONObject(text).optString("error")
                                .ifBlank { "Send failed (${resp.code})" }
                        } catch (e: Exception) {
                            "Send failed (${resp.code})"
                        }
                    }
                }
        } catch (e: Exception) {
            "Send failed — check connection"
        }
    }

    suspend fun action(id: Long, action: String): Boolean =
        withContext(Dispatchers.IO) {
            try {
                val payload = JSONObject().put("action", action).toString()
                http.newCall(
                    request("/api/messages/$id/action")
                        .post(
                            payload.toRequestBody(
                                "application/json".toMediaType(),
                            ),
                        ).build(),
                ).execute().use { it.isSuccessful }
            } catch (e: Exception) {
                false
            }
        }
}

@Composable
fun InboxScreen(theme: FleetTheme, glass: Color, radius: Dp) {
    val scope = rememberCoroutineScope()
    var messages by remember { mutableStateOf<List<MailItem>?>(null) }
    var failed by remember { mutableStateOf(false) }
    var refreshTick by remember { mutableStateOf(0) }
    var open by remember { mutableStateOf<MailItem?>(null) }
    var openBody by remember { mutableStateOf<String?>(null) }
    var refreshing by remember { mutableStateOf(false) }
    var composing by remember { mutableStateOf(false) }

    LaunchedEffect(refreshTick) {
        while (true) {
            val fresh = MailApi.messages()
            if (fresh != null) {
                messages = fresh
                failed = false
            } else if (messages == null) {
                failed = true
            }
            refreshing = false
            delay(120_000)
        }
    }

    val zone = ZoneId.systemDefault()
    fun dateText(ts: Long): String {
        if (ts <= 0) return ""
        val dt = Instant.ofEpochSecond(ts).atZone(zone)
        val today = LocalDate.now(zone)
        return when (dt.toLocalDate()) {
            today -> dt.format(DateTimeFormatter.ofPattern("h:mm a"))
            today.minusDays(1) -> "Yesterday"
            else -> dt.format(DateTimeFormatter.ofPattern("MMM d"))
        }
    }

    if (composing) {
        PageShell(theme = theme, title = "New mail", subtitle = null) {
            ComposeForm(
                theme = theme, glass = glass, radius = radius,
                onCancel = { composing = false },
                onSent = {
                    composing = false
                    refreshing = true
                    refreshTick++
                },
            )
        }
        return
    }

    PageShell(
        theme = theme, title = "Inbox",
        subtitle = messages?.let { list ->
            val unread = list.count { it.unread }
            if (unread > 0) "$unread unread" else "All read"
        },
        actionLabel = "+",
        onAction = { composing = true },
    ) {
        val current = open
        if (current != null) {
            Column(Modifier.fillMaxSize()) {
                Text(
                    "← Inbox", color = theme.accent, fontSize = 15.sp,
                    fontWeight = FontWeight.Bold,
                    modifier = Modifier.clickable {
                        open = null
                        openBody = null
                    }.padding(vertical = 6.dp),
                )
                Text(
                    current.subject, color = Color.White, fontSize = 20.sp,
                    fontWeight = FontWeight.Bold,
                )
                Text(
                    "${current.from} · ${dateText(current.dateTs)}",
                    color = PAGE_MUTED, fontSize = 13.sp,
                )
                Spacer(Modifier.height(10.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    listOf("Archive" to "archive", "Trash" to "trash")
                        .forEach { (label, action) ->
                            Box(
                                modifier = Modifier
                                    .clip(RoundedCornerShape(radius))
                                    .background(glass)
                                    .border(
                                        1.dp,
                                        Color.White.copy(alpha = 0.08f),
                                        RoundedCornerShape(radius),
                                    )
                                    .clickable {
                                        messages = messages?.filter {
                                            it.id != current.id
                                        }
                                        open = null
                                        openBody = null
                                        scope.launch {
                                            MailApi.action(
                                                current.id, action,
                                            )
                                        }
                                    }
                                    .padding(
                                        horizontal = 16.dp, vertical = 9.dp,
                                    ),
                            ) {
                                Text(
                                    label, color = Color.White,
                                    fontSize = 14.sp,
                                    fontWeight = FontWeight.Bold,
                                )
                            }
                        }
                }
                Spacer(Modifier.height(12.dp))
                LazyColumn(Modifier.fillMaxSize()) {
                    item {
                        Text(
                            openBody ?: "Loading…",
                            color = Color.White, fontSize = 15.sp,
                            lineHeight = 22.sp,
                        )
                        Spacer(Modifier.height(32.dp))
                    }
                }
            }
        } else {
            PullRefresh(
                refreshing = refreshing,
                onRefresh = {
                    refreshing = true
                    refreshTick++
                },
                modifier = Modifier.fillMaxSize(),
            ) {
            when {
                messages == null && failed -> PageMessage(
                    "Inbox unreachable or signed out — " +
                        "sign in on Main, then pull down",
                )
                messages == null -> PageMessage("Loading…")
                messages!!.isEmpty() -> PageMessage("Inbox zero")
                else -> LazyColumn(
                    modifier = Modifier.fillMaxSize(),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    items(messages!!, key = { it.id }) { msg ->
                        GlanceCard(glass, radius, onClick = {
                            open = msg
                            openBody = null
                            if (msg.unread) {
                                messages = messages?.map {
                                    if (it.id == msg.id) {
                                        it.copy(unread = false)
                                    } else {
                                        it
                                    }
                                }
                                scope.launch {
                                    MailApi.action(msg.id, "read")
                                }
                            }
                            scope.launch {
                                openBody = MailApi.body(msg.id)
                                    ?: "Could not load message"
                            }
                        }) {
                            Row(verticalAlignment = Alignment.Top) {
                                if (msg.unread) {
                                    Box(
                                        Modifier.padding(top = 7.dp)
                                            .size(8.dp)
                                            .clip(CircleShape)
                                            .background(theme.accent),
                                    )
                                    Spacer(Modifier.width(10.dp))
                                }
                                Column(Modifier.weight(1f)) {
                                    Row {
                                        Text(
                                            msg.from, color = Color.White,
                                            fontSize = 15.sp,
                                            fontWeight = if (msg.unread) {
                                                FontWeight.Bold
                                            } else {
                                                FontWeight.Medium
                                            },
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis,
                                            modifier = Modifier.weight(1f),
                                        )
                                        Text(
                                            dateText(msg.dateTs),
                                            color = PAGE_MUTED,
                                            fontSize = 12.sp,
                                        )
                                    }
                                    Text(
                                        msg.subject, color = Color.White,
                                        fontSize = 15.sp, maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                    if (msg.snippet.isNotBlank()) {
                                        Text(
                                            msg.snippet,
                                            color = PAGE_MUTED,
                                            fontSize = 13.sp, maxLines = 2,
                                            overflow = TextOverflow.Ellipsis,
                                        )
                                    }
                                }
                            }
                        }
                    }
                    item { Spacer(Modifier.height(28.dp)) }
                }
            }
            }
        }
    }
}

@Composable
private fun ComposeForm(
    theme: FleetTheme,
    glass: Color,
    radius: Dp,
    onCancel: () -> Unit,
    onSent: () -> Unit,
) {
    val scope = rememberCoroutineScope()
    var accounts by remember {
        mutableStateOf<List<MailApi.Account>>(emptyList())
    }
    var accountId by remember { mutableStateOf<Long?>(null) }
    var to by remember { mutableStateOf("") }
    var subject by remember { mutableStateOf("") }
    var body by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var error by remember { mutableStateOf<String?>(null) }

    LaunchedEffect(Unit) {
        accounts = MailApi.accounts()
        // Default sender: Riley's primary domain mailbox, else the
        // first connected account, else the first account.
        accountId = accounts.firstOrNull {
            it.email.equals("mail@rileyboughner.dev", true)
        }?.id ?: accounts.firstOrNull { it.connected }?.id
            ?: accounts.firstOrNull()?.id
    }

    Column(
        modifier = Modifier.fillMaxSize()
            .verticalScroll(rememberScrollState()),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        if (accounts.size > 1) {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("From", color = PAGE_MUTED, fontSize = 13.sp)
                accounts.forEach { account ->
                    ChoiceChip(
                        account.email, accountId == account.id,
                        theme, glass, radius,
                    ) { accountId = account.id }
                }
            }
        } else if (accounts.size == 1) {
            Text(
                "From ${accounts[0].email}",
                color = PAGE_MUTED, fontSize = 13.sp,
            )
        }
        FormField("To", to, { to = it }, theme, glass, radius)
        FormField(
            "Subject", subject, { subject = it }, theme, glass, radius,
        )
        FormField(
            "Message", body, { body = it }, theme, glass, radius,
            singleLine = false, minLines = 6,
        )
        error?.let {
            Text(it, color = Color(0xFFFF5C5C), fontSize = 14.sp)
        }
        PrimaryButton(
            if (busy) "Sending…" else "Send",
            enabled = to.isNotBlank() && accountId != null && !busy,
            theme = theme,
        ) {
            busy = true
            error = null
            scope.launch {
                val failure = MailApi.send(
                    accountId = accountId!!,
                    to = to.trim(),
                    subject = subject.trim(),
                    body = body,
                )
                busy = false
                if (failure == null) onSent() else error = failure
            }
        }
        Text(
            "Cancel", color = PAGE_MUTED, fontSize = 15.sp,
            modifier = Modifier.clickable { onCancel() }
                .padding(vertical = 6.dp),
        )
        Spacer(Modifier.height(28.dp))
    }
}

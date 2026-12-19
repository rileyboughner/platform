package dev.rileyboughner.launcher

import android.app.UiModeManager
import android.app.role.RoleManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.Color
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.ActivityResultLauncher
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsControllerCompat
import dev.rileyboughner.launcher.calendar.CalendarRepository
import dev.rileyboughner.launcher.dashboard.DashboardRepository
import dev.rileyboughner.launcher.duolingo.DuolingoRepository
import dev.rileyboughner.launcher.homeassistant.HomeAssistantRepository
import dev.rileyboughner.launcher.jellyfin.JellyfinRepository
import dev.rileyboughner.launcher.settings.SettingsActivity
import dev.rileyboughner.launcher.settings.SettingsRepository
import dev.rileyboughner.launcher.settings.TokenSyncApi
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.launch
import dev.rileyboughner.launcher.theme.MonoLauncherTheme
import dev.rileyboughner.launcher.theme.ThemeSyncPoller
import dev.rileyboughner.launcher.theme.ThemeSyncRepository
import dev.rileyboughner.launcher.loom.LoomTasksRepository
import dev.rileyboughner.launcher.theme.paletteFor
import dev.rileyboughner.launcher.weather.WeatherRepository
import dev.rileyboughner.launcher.ui.LauncherPagerScreen
import dev.rileyboughner.launcher.update.UpdatePrompt
import dev.rileyboughner.launcher.update.UpdateRepository

/**
 * Phone/tablet entry point. Declares the HOME + LAUNCHER intent filters in
 * AndroidManifest.xml, so Android offers this activity when the user picks
 * a default home app in Settings → Apps → Default apps → Home app.
 *
 * Hosts the 5-page pager (Dashboard | Home Assistant | Apps | Calendar |
 * Todo) — see [LauncherPagerScreen] for page order — in the minimal
 * black-and-white [MonoLauncherTheme].
 */
class MainActivity : ComponentActivity() {

    private lateinit var appListRepository: AppListRepository
    private lateinit var calendarRepository: CalendarRepository
    // The Todo page reads from Loom Tasks now; the Todoist repository
    // (todoist/ package) is retained as a fallback and is no longer wired
    // into the pager.
    private lateinit var loomTasksRepository: LoomTasksRepository
    private lateinit var jellyfinRepository: JellyfinRepository
    private lateinit var homeAssistantRepository: HomeAssistantRepository
    private lateinit var dashboardRepository: DashboardRepository
    private lateinit var duolingoRepository: DuolingoRepository
    private lateinit var weatherRepository: WeatherRepository
    private lateinit var updateRepository: UpdateRepository
    private lateinit var themeSyncRepository: ThemeSyncRepository

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Belt-and-suspenders alongside Theme.Launcher.Wallpaper's
        // android:windowShowWallpaper — some OEM skins have been known to
        // ignore the theme attribute alone, but respect the window flag.
        window.addFlags(WindowManager.LayoutParams.FLAG_SHOW_WALLPAPER)
        enableEdgeToEdge()
        val settingsRepository = SettingsRepository(applicationContext)
        appListRepository = AppListRepository(applicationContext)
        calendarRepository = CalendarRepository(applicationContext)
        settingsRepository.migrateBakedLoomAppPasswordIfNeeded()
        // Pull the Loom app password from the token server when reachable
        // (LAN/tailnet) so it stays current without Riley pasting it;
        // failure keeps whatever is already saved.
        lifecycleScope.launch {
            TokenSyncApi.fetchTokens()?.loomAppPassword?.let {
                settingsRepository.setLoomAppPassword(it)
            }
        }
        loomTasksRepository = LoomTasksRepository(settingsRepository)
        jellyfinRepository = JellyfinRepository(settingsRepository)
        homeAssistantRepository = HomeAssistantRepository(settingsRepository)
        dashboardRepository = DashboardRepository()
        duolingoRepository = DuolingoRepository(applicationContext, settingsRepository)
        weatherRepository = WeatherRepository(applicationContext)
        updateRepository = UpdateRepository(applicationContext)
        themeSyncRepository = ThemeSyncRepository(applicationContext, settingsRepository)

        // MainActivity is reachable directly (LAUNCHER category, for
        // development) in addition to via HomeRouterActivity, which already
        // never sends a television here -- so this re-derives the same
        // check HomeRouterActivity uses rather than trusting that it's
        // always the only path in. Theme sync on a television is
        // TvMainActivity's job (pollTv + the drawn background), so this
        // activity's poller stays phone/tablet-only.
        val uiModeManager = getSystemService(UI_MODE_SERVICE) as UiModeManager
        val isTelevision = uiModeManager.currentModeType == Configuration.UI_MODE_TYPE_TELEVISION

        setContent {
            var palette by remember { mutableStateOf(paletteFor(settingsRepository.getSyncTheme())) }

            if (!isTelevision) {
                ThemeSyncPoller {
                    themeSyncRepository.poll()?.let { themeKey -> palette = paletteFor(themeKey) }
                }
            }

            MonoLauncherTheme(palette = palette) {
                LauncherPagerScreen(
                    appListRepository = appListRepository,
                    calendarRepository = calendarRepository,
                    loomTasksRepository = loomTasksRepository,
                    jellyfinRepository = jellyfinRepository,
                    homeAssistantRepository = homeAssistantRepository,
                    dashboardRepository = dashboardRepository,
                    duolingoRepository = duolingoRepository,
                    weatherRepository = weatherRepository,
                    settingsRepository = settingsRepository,
                    onOpenSettings = { startActivity(Intent(this, SettingsActivity::class.java)) },
                )

                UpdatePrompt(updateRepository)

                DefaultHomePrompt()
            }
        }
    }

    // True edge-to-edge: content (and the wallpaper, via the Wallpaper theme
    // variant) draws the full window including behind the status/nav bars
    // (decorFitsSystemWindow = false), and the bars themselves stay shown
    // but transparent rather than hidden. v8 tried hiding the bars outright
    // via WindowInsetsController, but that legacy-adjacent approach (plus
    // the theme's android:windowFullscreen=true) left a solid opaque band
    // where the status bar sits instead of actually hiding or showing
    // through it — see themes.xml for the fuller explanation. Every pager
    // page already applies its own safeDrawingPadding(), so switching to
    // "shown but transparent" doesn't require any page-content changes.
    private fun enableEdgeToEdge() {
        WindowCompat.setDecorFitsSystemWindows(window, false)
        window.statusBarColor = Color.TRANSPARENT
        window.navigationBarColor = Color.TRANSPARENT
        WindowInsetsControllerCompat(window, window.decorView).isAppearanceLightStatusBars = false
    }

    // Re-applies on every focus regain — some OEM skins (and returning from
    // a system dialog/share sheet) otherwise reset the bar colors back to
    // opaque instead of leaving them transparent.
    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) enableEdgeToEdge()
    }
}

/**
 * One-time "set Boner as your home app?" prompt, shown on launch when
 * Boner is not the current default launcher. Never blocks the launcher:
 * the pager is already composed underneath and the dialog is dismissible.
 * Only ever prompts once per install — dismissing (either button, or
 * tapping outside) records that and it never shows again. Nothing is
 * changed without Riley's tap on "Set as default".
 */
@Composable
private fun DefaultHomePrompt() {
    val context = LocalContext.current
    var showPrompt by remember { mutableStateOf(false) }
    val prefs = remember { context.getSharedPreferences(PREFS_DEFAULT_HOME, Context.MODE_PRIVATE) }
    val roleRequestLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) {
        // The system owns the outcome (granted / not); the next launch
        // re-checks isDefaultLauncher(), and the prompt is already
        // recorded dismissed, so a declined request never nags again.
    }

    LaunchedEffect(Unit) {
        if (!prefs.getBoolean(KEY_DEFAULT_HOME_DISMISSED, false) && !isDefaultLauncher(context)) {
            showPrompt = true
        }
    }

    fun dismiss() {
        prefs.edit().putBoolean(KEY_DEFAULT_HOME_DISMISSED, true).apply()
        showPrompt = false
    }

    if (showPrompt) {
        AlertDialog(
            onDismissRequest = ::dismiss,
            title = { Text("Set Boner as your home app?") },
            text = { Text("Boner isn't your default launcher yet. Set it as default so the home button opens Boner.") },
            confirmButton = {
                TextButton(
                    onClick = {
                        dismiss()
                        openDefaultHomeChooser(context, roleRequestLauncher)
                    },
                ) { Text("Set as default") }
            },
            dismissButton = {
                TextButton(onClick = ::dismiss) { Text("Not now") }
            },
        )
    }
}

private const val PREFS_DEFAULT_HOME = "launcher_default_home_prefs"
private const val KEY_DEFAULT_HOME_DISMISSED = "default_home_prompt_dismissed"

/** True when this app is the system's current default home app. */
private fun isDefaultLauncher(context: Context): Boolean {
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
        val roleManager = context.getSystemService(RoleManager::class.java)
        if (roleManager?.isRoleHeld(RoleManager.ROLE_HOME) == true) return true
    }
    // Pre-Q, and as a fallback when the role check is inconclusive:
    // resolve the default HOME activity and compare package names.
    val intent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)
    val resolveInfo = context.packageManager.resolveActivity(intent, PackageManager.MATCH_DEFAULT_ONLY)
    return resolveInfo?.activityInfo?.packageName == context.packageName
}

/**
 * Opens the system flow to choose the default home app: the RoleManager
 * role request on API 29+, falling back to the default-apps Settings
 * screen (ACTION_HOME_SETTINGS) where the role request is unavailable.
 */
private fun openDefaultHomeChooser(
    context: Context,
    launcher: ActivityResultLauncher<Intent>,
) {
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
        val roleManager = context.getSystemService(RoleManager::class.java)
        val intent = roleManager?.createRequestRoleIntent(RoleManager.ROLE_HOME)
        if (intent != null) {
            launcher.launch(intent)
            return
        }
    }
    context.startActivity(Intent(Settings.ACTION_HOME_SETTINGS))
}

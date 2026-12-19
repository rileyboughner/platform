package dev.rileyboughner.launcher.loom

import dev.rileyboughner.launcher.settings.SettingsRepository
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.IOException

sealed interface LoomTasksResult<out T> {
    data class Success<T>(val value: T) : LoomTasksResult<T>

    /** [detail] is the real failure (HTTP status or exception message) shown alongside [message]. */
    data class Error(val message: String, val detail: String? = null) : LoomTasksResult<Nothing>
}

/**
 * Orchestrates Loom Tasks (CalDAV VTODO) calls for the Todo page:
 * resolves the saved Loom username + app password, runs network I/O
 * off the main thread, and turns every failure into a
 * [LoomTasksResult.Error] — this must never let an exception reach
 * the UI and crash the launcher.
 */
class LoomTasksRepository(private val settingsRepository: SettingsRepository) {

    fun hasCredentials(): Boolean =
        settingsRepository.getLoomAppPassword() != null

    /**
     * Fetches every VTODO from the Loom Tasks calendar, keeping only
     * the ones that are not completed. Recurring tasks are returned as a
     * single entry each (their recurrences are not expanded).
     */
    suspend fun fetchTasks(): LoomTasksResult<List<LoomTask>> = withContext(Dispatchers.IO) {
        val username = settingsRepository.getLoomUsername()
        val appPassword = settingsRepository.getLoomAppPassword()
        if (appPassword == null) {
            return@withContext LoomTasksResult.Error(
                "No Loom app password saved. Sync tokens from the server in Settings, or add one from Loom profile Sync.",
            )
        }
        try {
            val xml = LoomCalDav.reportTasks(username, appPassword)
            val tasks = LoomCalDav.extractCalendarData(xml)
                .mapNotNull { (href, ics) -> parseVTodo(ics, href) }
                .filter { it.status != "COMPLETED" }
            LoomTasksResult.Success(tasks)
        } catch (e: IOException) {
            LoomTasksResult.Error(
                "Couldn't reach Loom. Check your connection and try again.",
                detail = e.message,
            )
        } catch (e: Exception) {
            LoomTasksResult.Error(
                "Couldn't load tasks from Loom.",
                detail = e.message ?: e::class.java.simpleName,
            )
        }
    }

    /** Marks a task completed by PUT-ing its VTODO back with STATUS:COMPLETED. */
    suspend fun completeTask(task: LoomTask): LoomTasksResult<Unit> = withContext(Dispatchers.IO) {
        val username = settingsRepository.getLoomUsername()
        val appPassword = settingsRepository.getLoomAppPassword()
        if (appPassword == null) {
            return@withContext LoomTasksResult.Error("No Loom app password saved.")
        }
        try {
            LoomCalDav.putTask(username, appPassword, task.href, markCompletedIcs(task))
            LoomTasksResult.Success(Unit)
        } catch (e: IOException) {
            LoomTasksResult.Error(
                "Couldn't reach Loom. Check your connection and try again.",
                detail = e.message,
            )
        } catch (e: Exception) {
            LoomTasksResult.Error(
                "Couldn't complete that task.",
                detail = e.message ?: e::class.java.simpleName,
            )
        }
    }
}

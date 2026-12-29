package com.duellinks.core.automation

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.io.File
import java.io.PrintWriter
import java.io.StringWriter
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean

class StopRequestedException(message: String = "用户已停止任务") : CancellationException(message)

data class RuntimeSnapshot(
    val running: Boolean = false,
    val paused: Boolean = false,
    val statusText: String = "待机就绪",
    val progressCurrent: Int = 0,
    val progressTotal: Int = 0,
)

/**
 * Thread/coroutine-safe Pause / Resume / Stop control + live log ring buffer shared by UI & Floating Overlay.
 */
object ExecutionControl {
    private val stopFlag = AtomicBoolean(false)
    private val pauseFlag = AtomicBoolean(false)

    private val _snapshot = MutableStateFlow(RuntimeSnapshot())
    val snapshot: StateFlow<RuntimeSnapshot> = _snapshot.asStateFlow()

    private val _logs = MutableStateFlow<List<String>>(emptyList())
    val logs: StateFlow<List<String>> = _logs.asStateFlow()

    private const val MAX_LOGS = 1500
    private const val MAX_PERSISTED_BYTES = 1024L * 1024L // 1 MB cap
    private val logLock = Any()

    @Volatile
    private var persistentLogFile: File? = null

    fun initPersistentLog(file: File) {
        synchronized(logLock) {
            try {
                file.parentFile?.mkdirs()
                if (file.isFile && file.length() > MAX_PERSISTED_BYTES) {
                    val tail = runCatching { file.readLines(Charsets.UTF_8).takeLast(400) }.getOrDefault(emptyList())
                    file.writeText(tail.joinToString("\n") + "\n", Charsets.UTF_8)
                }
                persistentLogFile = file
            } catch (_: Throwable) {
            }
        }
    }

    fun readPersistentLogTail(maxLines: Int = 400): String {
        val file = persistentLogFile ?: return ""
        return synchronized(logLock) {
            try {
                if (!file.isFile) return@synchronized ""
                file.readLines(Charsets.UTF_8).takeLast(maxLines).joinToString("\n")
            } catch (_: Throwable) {
                ""
            }
        }
    }

    private fun nowTimeStr(): String = SimpleDateFormat("HH:mm:ss.SSS", Locale.getDefault()).format(Date())

    fun reset(status: String = "启动中...") {
        stopFlag.set(false)
        pauseFlag.set(false)
        _snapshot.value = RuntimeSnapshot(running = true, paused = false, statusText = status)
    }

    fun requestStop() {
        stopFlag.set(true)
        pauseFlag.set(false)
        _snapshot.value = _snapshot.value.copy(paused = false, statusText = "正在停止...")
    }

    fun togglePause(): Boolean {
        val next = !pauseFlag.get()
        pauseFlag.set(next)
        _snapshot.value = _snapshot.value.copy(
            paused = next,
            statusText = if (next) "已暂停（点击继续）" else "已恢复运行",
        )
        return next
    }

    fun isStopRequested(): Boolean = stopFlag.get()
    fun isPaused(): Boolean = pauseFlag.get()

    fun updateStatus(text: String, current: Int? = null, total: Int? = null) {
        val cur = _snapshot.value
        _snapshot.value = cur.copy(
            statusText = text,
            progressCurrent = current ?: cur.progressCurrent,
            progressTotal = total ?: cur.progressTotal,
        )
    }

    fun markFinished(finalStatus: String = "待机就绪") {
        stopFlag.set(false)
        pauseFlag.set(false)
        _snapshot.value = _snapshot.value.copy(
            running = false,
            paused = false,
            statusText = finalStatus,
        )
    }

    fun log(tag: String, message: String) {
        val line = "${nowTimeStr()} [$tag] $message"
        synchronized(logLock) {
            val updated = (_logs.value + line).takeLast(MAX_LOGS)
            _logs.value = updated
            try {
                persistentLogFile?.appendText("$line\n", Charsets.UTF_8)
            } catch (_: Throwable) {
            }
        }
    }

    fun logThrowable(tag: String, message: String, throwable: Throwable) {
        val sw = StringWriter()
        throwable.printStackTrace(PrintWriter(sw))
        val stackLines = sw.toString().lineSequence().take(20).joinToString("\n")
        log(tag, "$message\n$stackLines")
    }

    fun clearLogs() {
        synchronized(logLock) {
            _logs.value = emptyList()
            try {
                persistentLogFile?.writeText("", Charsets.UTF_8)
            } catch (_: Throwable) {
            }
        }
    }

    suspend fun checkControl() {
        if (stopFlag.get()) throw StopRequestedException()
        while (pauseFlag.get()) {
            if (stopFlag.get()) throw StopRequestedException()
            delay(150L)
        }
    }

    suspend fun interruptibleDelay(ms: Long) {
        var remaining = ms.coerceAtLeast(0L)
        while (remaining > 0L) {
            checkControl()
            val step = remaining.coerceAtMost(120L)
            delay(step)
            remaining -= step
        }
        checkControl()
    }
}

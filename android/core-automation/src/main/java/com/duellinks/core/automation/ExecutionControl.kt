package com.duellinks.core.automation

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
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

    private const val MAX_LOGS = 400
    private val timeFmt = SimpleDateFormat("HH:mm:ss", Locale.getDefault())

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
        val line = "${timeFmt.format(Date())} [$tag] $message"
        val updated = (_logs.value + line).takeLast(MAX_LOGS)
        _logs.value = updated
    }

    fun clearLogs() {
        _logs.value = emptyList()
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

package com.duellinks.deckimporter.data

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Process
import androidx.core.content.FileProvider
import com.duellinks.core.automation.ExecutionControl
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.TimeUnit

object DiagnosticLogExporter {

    data class EnvironmentInfo(
        val appVersionName: String,
        val appVersionCode: Int,
        val accessibilityReady: Boolean,
        val overlayReady: Boolean,
        val captureReady: Boolean,
        val ydkFileName: String?,
        val ydkLength: Int,
    )

    fun defaultFileName(now: Date = Date()): String {
        val ts = SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(now)
        return "dl_deck_importer_debug_$ts.txt"
    }

    fun buildReport(
        env: EnvironmentInfo,
        config: ImportConfig,
        memoryLogs: List<String>,
        persistedTail: String = "",
        logcatText: String = "",
        deviceSummary: String = collectDeviceSummary(),
        now: Date = Date(),
    ): String {
        val snap = ExecutionControl.snapshot.value
        val ts = SimpleDateFormat("yyyy-MM-dd HH:mm:ss.SSS Z", Locale.US).format(now)
        val rt = Runtime.getRuntime()
        val usedMb = (rt.totalMemory() - rt.freeMemory()) / (1024 * 1024)
        val totalMb = rt.totalMemory() / (1024 * 1024)
        val maxMb = rt.maxMemory() / (1024 * 1024)

        val sb = StringBuilder(8192)
        sb.appendLine("========================================")
        sb.appendLine("Duel Links 卡组导入器 诊断日志报告")
        sb.appendLine("========================================")
        sb.appendLine("导出时间: $ts")
        sb.appendLine("软件版本: v${env.appVersionName} (versionCode=${env.appVersionCode})")
        sb.appendLine("设备信息: $deviceSummary")
        sb.appendLine("JVM 内存: used=${usedMb}MB / total=${totalMb}MB / max=${maxMb}MB")
        sb.appendLine()
        sb.appendLine("--- 权限与运行状态 ---")
        sb.appendLine("无障碍服务: ${env.accessibilityReady}")
        sb.appendLine("悬浮窗权限: ${env.overlayReady}")
        sb.appendLine("屏幕捕获服务: ${env.captureReady}")
        sb.appendLine(
            "运行快照: running=${snap.running}, paused=${snap.paused}, " +
                "stopRequested=${ExecutionControl.isStopRequested()}, " +
                "progress=${snap.progressCurrent}/${snap.progressTotal}, status='${snap.statusText}'",
        )
        sb.appendLine()
        sb.appendLine("--- 当前导入配置 ---")
        sb.appendLine("source: ${config.source}")
        sb.appendLine("ydkFile: ${env.ydkFileName ?: "(none)"} (chars=${env.ydkLength})")
        sb.appendLine("world: ${config.world}, character: '${config.character}', slotIndex: ${config.slotIndex}, useCurrentEditor: ${config.useCurrentEditor}")
        sb.appendLine("deckName: '${config.deckName}', skill: '${config.skill}', importSkill: ${config.importSkill}, autoSave: ${config.autoSave}")
        sb.appendLine("overwritePolicy: ${config.overwritePolicy.code}, updateMirror: '${config.updateMirror}'")
        sb.appendLine()
        sb.appendLine("--- 内存运行日志 (${memoryLogs.size} 条) ---")
        if (memoryLogs.isEmpty()) {
            sb.appendLine("(空)")
        } else {
            memoryLogs.forEach { sb.appendLine(it) }
        }

        if (persistedTail.isNotBlank()) {
            sb.appendLine()
            sb.appendLine("--- 持久化历史日志（含上次崩溃前记录） ---")
            sb.appendLine(persistedTail.trimEnd())
        }

        if (logcatText.isNotBlank()) {
            sb.appendLine()
            sb.appendLine("--- 进程 Logcat (最近记录) ---")
            sb.appendLine(logcatText.trimEnd())
        }
        return sb.toString()
    }

    fun collectDeviceSummary(): String {
        return try {
            "Android ${Build.VERSION.RELEASE} (SDK ${Build.VERSION.SDK_INT}), " +
                "${Build.MANUFACTURER} ${Build.BRAND} ${Build.MODEL} (${Build.DEVICE})"
        } catch (_: Throwable) {
            "JVM (${System.getProperty("os.name")} / Java ${System.getProperty("java.version")})"
        }
    }

    fun collectProcessLogcat(maxLines: Int = 300): String {
        return try {
            val pid = Process.myPid()
            val proc = ProcessBuilder("logcat", "-d", "-v", "time", "-t", maxLines.toString(), "--pid=$pid")
                .redirectErrorStream(true)
                .start()
            val finished = proc.waitFor(3, TimeUnit.SECONDS)
            val output = proc.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
            if (!finished) {
                proc.destroy()
            }
            output.trim()
        } catch (t: Throwable) {
            "(无法抓取 logcat: ${t::class.java.simpleName}: ${t.message})"
        }
    }

    fun writeReportToCacheFile(context: Context, reportText: String, fileName: String = defaultFileName()): File {
        val dir = File(context.cacheDir, "logs").apply { mkdirs() }
        // Clean up old exported files, keep latest 10
        dir.listFiles()
            ?.sortedByDescending { it.lastModified() }
            ?.drop(9)
            ?.forEach { runCatching { it.delete() } }

        val target = File(dir, fileName)
        target.writeText(reportText, Charsets.UTF_8)
        return target
    }

    fun copyToClipboard(context: Context, reportText: String) {
        val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        cm.setPrimaryClip(ClipData.newPlainText("DLDeckImporterDebugLog", reportText))
    }

    fun createShareIntent(context: Context, logFile: File): Intent {
        val uri = FileProvider.getUriForFile(
            context,
            "${context.packageName}.updater.fileprovider",
            logFile,
        )
        val send = Intent(Intent.ACTION_SEND).apply {
            type = "text/plain"
            putExtra(Intent.EXTRA_SUBJECT, "Duel Links 卡组导入器诊断日志 (${logFile.name})")
            putExtra(Intent.EXTRA_STREAM, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        return Intent.createChooser(send, "分享诊断日志")
    }
}

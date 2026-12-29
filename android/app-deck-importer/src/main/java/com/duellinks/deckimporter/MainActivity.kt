package com.duellinks.deckimporter

import android.app.Activity
import android.content.Intent
import android.media.projection.MediaProjectionManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.OpenableColumns
import android.provider.Settings
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import com.duellinks.core.automation.BotAccessibilityService
import com.duellinks.core.automation.ExecutionControl
import com.duellinks.core.automation.ScreenCaptureService
import com.duellinks.core.updater.AppUpdater
import com.duellinks.core.updater.DataAssetUpdater
import com.duellinks.core.updater.UpdateCheckResult
import com.duellinks.core.updater.UpdateManifest
import com.duellinks.deckimporter.data.CardDatabase
import com.duellinks.deckimporter.data.ConfigStore
import com.duellinks.deckimporter.data.DeckSourceParser
import com.duellinks.deckimporter.data.DiagnosticLogExporter
import com.duellinks.deckimporter.data.ImportConfig
import com.duellinks.deckimporter.data.SkillMapper
import com.duellinks.deckimporter.overlay.DeckOverlayService
import com.duellinks.deckimporter.ui.DeckImporterScreen
import com.duellinks.deckimporter.ui.DeckImporterTheme
import com.duellinks.deckimporter.ui.PermissionUiState
import com.duellinks.deckimporter.ui.UpdaterUiState
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

class MainActivity : ComponentActivity() {

    private lateinit var configStore: ConfigStore
    private lateinit var appUpdater: AppUpdater
    private lateinit var assetUpdater: DataAssetUpdater

    private var configState by mutableStateOf(ImportConfig())
    private var ydkFileName by mutableStateOf<String?>(null)
    private var permState by mutableStateOf(PermissionUiState(false, false, false))
    private var updaterState by mutableStateOf(UpdaterUiState())

    private val captureLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) { res ->
        if (res.resultCode == Activity.RESULT_OK && res.data != null) {
            val svc = Intent(this, ScreenCaptureService::class.java).apply {
                action = ScreenCaptureService.ACTION_START
                putExtra(ScreenCaptureService.EXTRA_RESULT_CODE, res.resultCode)
                putExtra(ScreenCaptureService.EXTRA_DATA_INTENT, res.data)
            }
            ContextCompat.startForegroundService(this, svc)
            Toast.makeText(this, "屏幕识别权限已授予", Toast.LENGTH_SHORT).show()
            window.decorView.postDelayed({ refreshPermissions() }, 400L)
        } else {
            Toast.makeText(this, "未授予屏幕识别权限", Toast.LENGTH_SHORT).show()
        }
    }

    private val ydkPickerLauncher = registerForActivityResult(
        ActivityResultContracts.OpenDocument(),
    ) { uri: Uri? ->
        if (uri == null) return@registerForActivityResult
        try {
            val content = contentResolver.openInputStream(uri)?.bufferedReader(Charsets.UTF_8)?.use { it.readText() }
            if (!content.isNullOrBlank()) {
                DeckOverlayService.pendingYdkText = content
                ydkFileName = queryDisplayName(uri) ?: "selected.ydk"
                ExecutionControl.log("DeckImport", "已加载本地卡组文件: $ydkFileName")
            }
        } catch (e: Exception) {
            Toast.makeText(this, "读取 .ydk 失败: ${e.message}", Toast.LENGTH_LONG).show()
        }
    }

    private val saveLogLauncher = registerForActivityResult(
        ActivityResultContracts.CreateDocument("text/plain"),
    ) { uri: Uri? ->
        if (uri == null) return@registerForActivityResult
        lifecycleScope.launch {
            try {
                val report = buildDiagnosticReportAsync()
                withContext(Dispatchers.IO) {
                    contentResolver.openOutputStream(uri)?.use { out ->
                        out.write(report.toByteArray(Charsets.UTF_8))
                    } ?: throw IllegalStateException("无法打开目标文件流")
                }
                Toast.makeText(this@MainActivity, "诊断日志已保存", Toast.LENGTH_LONG).show()
            } catch (e: Exception) {
                Toast.makeText(this@MainActivity, "保存日志失败: ${e.message}", Toast.LENGTH_LONG).show()
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        ExecutionControl.initPersistentLog(File(filesDir, "logs/session.log"))
        ExecutionControl.log("App", "启动 Duel Links 卡组导入器 v${BuildConfig.VERSION_NAME} (${BuildConfig.VERSION_CODE})")
        configStore = ConfigStore(this)
        appUpdater = AppUpdater(
            context = this,
            manifestUrl = BuildConfig.UPDATE_MANIFEST_URL,
            currentVersionCode = BuildConfig.VERSION_CODE,
            currentVersionName = BuildConfig.VERSION_NAME,
        )
        assetUpdater = DataAssetUpdater(this)
        configState = configStore.load()
        handleShareIntent(intent)
        refreshPermissions()

        setContent {
            DeckImporterTheme {
                val logs by ExecutionControl.logs.collectAsState()
                DeckImporterScreen(
                    config = configState,
                    ydkFileName = ydkFileName,
                    perms = permState,
                    updaterState = updaterState,
                    logs = logs,
                    onConfigChange = { updated ->
                        configState = updated
                        configStore.save(updated)
                    },
                    onPickYdkFile = { ydkPickerLauncher.launch(arrayOf("*/*")) },
                    onClearYdkFile = {
                        DeckOverlayService.pendingYdkText = null
                        ydkFileName = null
                    },
                    onOpenAccessibility = {
                        startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
                    },
                    onOpenOverlayPerm = {
                        val i = Intent(
                            Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                            Uri.parse("package:$packageName"),
                        )
                        startActivity(i)
                    },
                    onRequestCapture = {
                        val mgr = getSystemService(MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
                        captureLauncher.launch(mgr.createScreenCaptureIntent())
                    },
                    onLaunchFloatingAndGame = { launchOverlayAndGame() },
                    onCheckAppUpdate = { checkAppUpdate() },
                    onConfirmAppUpdate = { manifest -> downloadAndInstallUpdate(manifest) },
                    onDismissUpdateDialog = { updaterState = updaterState.copy(availableManifest = null) },
                    onHotUpdateAssets = { hotUpdateCardAndSkillAssets() },
                    onShareLogs = { shareDiagnosticLogs() },
                    onSaveLogsToFile = {
                        saveLogLauncher.launch(DiagnosticLogExporter.defaultFileName())
                    },
                    onCopyLogs = { copyDiagnosticLogs() },
                    onClearLogs = { ExecutionControl.clearLogs() },
                )
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleShareIntent(intent)
    }

    override fun onResume() {
        super.onResume()
        // Sync any overwrite policy change persisted from the over-game dialog
        configState = configStore.load()
        refreshPermissions()
    }

    private fun handleShareIntent(intent: Intent?) {
        if (intent?.action == Intent.ACTION_SEND && intent.type == "text/plain") {
            val shared = intent.getStringExtra(Intent.EXTRA_TEXT)?.trim()
            if (!shared.isNullOrEmpty()) {
                val updated = configState.copy(source = shared)
                configState = updated
                configStore.save(updated)
                Toast.makeText(this, "已接收分享的卡组链接", Toast.LENGTH_SHORT).show()
            }
        }
    }

    private fun refreshPermissions() {
        permState = PermissionUiState(
            accessibilityReady = BotAccessibilityService.isConnected(),
            overlayReady = Settings.canDrawOverlays(this),
            captureReady = ScreenCaptureService.isReady(),
        )
    }

    private fun launchOverlayAndGame() {
        val src = configState.source.trim()
        // Fast path: Konami official share link -> launch Duel Links directly with 0 permissions needed!
        if (DeckOverlayService.pendingYdkText.isNullOrBlank() && DeckSourceParser.isKonamiOfficialLink(src)) {
            try {
                startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(src)))
                return
            } catch (e: Exception) {
                Toast.makeText(this, "拉起官方链接失败: ${e.message}", Toast.LENGTH_LONG).show()
                return
            }
        }

        if (src.isEmpty() && DeckOverlayService.pendingYdkText.isNullOrBlank()) {
            Toast.makeText(this, "请先粘贴卡组链接、ydke:// 或选择 .ydk 文件", Toast.LENGTH_SHORT).show()
            return
        }
        if (!Settings.canDrawOverlays(this)) {
            Toast.makeText(this, "请先授予「悬浮窗」权限", Toast.LENGTH_SHORT).show()
            return
        }
        if (!BotAccessibilityService.isConnected()) {
            Toast.makeText(this, "请先开启「无障碍手势服务」", Toast.LENGTH_SHORT).show()
            return
        }
        if (!ScreenCaptureService.isReady()) {
            Toast.makeText(this, "请先点击「立即授权」开启屏幕识别", Toast.LENGTH_SHORT).show()
            return
        }

        configStore.save(configState)
        val svc = Intent(this, DeckOverlayService::class.java).apply {
            action = DeckOverlayService.ACTION_SHOW
        }
        ContextCompat.startForegroundService(this, svc)

        // Jump straight into Yu-Gi-Oh! Duel Links if installed
        val gameIntent = packageManager.getLaunchIntentForPackage("jp.konami.duellinks")
        if (gameIntent != null) {
            startActivity(gameIntent)
        } else {
            Toast.makeText(this, "悬浮窗已启动，请手动切到《决斗链接》后点击「开始导入」", Toast.LENGTH_LONG).show()
        }
    }

    private fun checkAppUpdate() {
        lifecycleScope.launch {
            updaterState = updaterState.copy(busy = true, statusText = "正在检查新版本...")
            when (val res = appUpdater.checkForUpdate(configState.updateMirror)) {
                is UpdateCheckResult.Available -> {
                    updaterState = updaterState.copy(
                        busy = false,
                        statusText = "发现新版本 v${res.manifest.versionName}",
                        availableManifest = res.manifest,
                    )
                }
                is UpdateCheckResult.UpToDate -> {
                    updaterState = updaterState.copy(
                        busy = false,
                        statusText = "已是最新版本 v${res.currentVersionName}",
                    )
                }
                is UpdateCheckResult.Failed -> {
                    updaterState = updaterState.copy(
                        busy = false,
                        statusText = "检查更新失败: ${res.reason}",
                    )
                }
            }
        }
    }

    private fun downloadAndInstallUpdate(manifest: UpdateManifest) {
        if (!appUpdater.canRequestPackageInstalls()) {
            Toast.makeText(this, "请先允许「安装未知应用」权限后再点更新", Toast.LENGTH_LONG).show()
            startActivity(appUpdater.createInstallPermissionIntent())
            return
        }
        lifecycleScope.launch {
            updaterState = updaterState.copy(
                busy = true,
                availableManifest = null,
                statusText = "正在下载 v${manifest.versionName}...",
                downloadProgress = 0f,
            )
            try {
                val apk = appUpdater.downloadApk(manifest, configState.updateMirror) { dl, total ->
                    val pct = if (total > 0) dl.toFloat() / total.toFloat() else 0f
                    runOnUiThread {
                        updaterState = updaterState.copy(
                            downloadProgress = pct,
                            statusText = "正在下载 v${manifest.versionName} (${(pct * 100).toInt()}%)",
                        )
                    }
                }
                updaterState = updaterState.copy(
                    busy = false,
                    downloadProgress = null,
                    statusText = "下载完成，正在拉起安装器...",
                )
                appUpdater.installApk(apk)
            } catch (e: Exception) {
                updaterState = updaterState.copy(
                    busy = false,
                    downloadProgress = null,
                    statusText = "下载更新失败: ${e.message}",
                )
            }
        }
    }

    private fun hotUpdateCardAndSkillAssets() {
        lifecycleScope.launch {
            updaterState = updaterState.copy(busy = true, statusText = "正在更新离线卡库与技能映射表...")
            try {
                assetUpdater.updateAsset(
                    fileName = SkillMapper.ASSET_NAME,
                    rawUrl = BuildConfig.SKILL_MAP_RAW_URL,
                    mirrorPrefix = configState.updateMirror,
                )
                assetUpdater.updateAsset(
                    fileName = CardDatabase.ASSET_NAME,
                    rawUrl = BuildConfig.CARDS_DB_RAW_URL,
                    mirrorPrefix = configState.updateMirror,
                ) { dl, total ->
                    if (total > 0) {
                        val pct = dl.toFloat() / total.toFloat()
                        runOnUiThread {
                            updaterState = updaterState.copy(
                                downloadProgress = pct,
                                statusText = "更新离线卡库中 (${(pct * 100).toInt()}%)",
                            )
                        }
                    }
                }
                val cnt = withContext(Dispatchers.IO) {
                    CardDatabase(this@MainActivity).loadedCount()
                }
                updaterState = updaterState.copy(
                    busy = false,
                    downloadProgress = null,
                    statusText = "卡库热更新成功（共 $cnt 张卡片，免重装生效）",
                )
            } catch (e: Exception) {
                updaterState = updaterState.copy(
                    busy = false,
                    downloadProgress = null,
                    statusText = "卡库更新失败: ${e.message}",
                )
            }
        }
    }

    private suspend fun buildDiagnosticReportAsync(): String {
        refreshPermissions()
        val env = DiagnosticLogExporter.EnvironmentInfo(
            appVersionName = BuildConfig.VERSION_NAME,
            appVersionCode = BuildConfig.VERSION_CODE,
            accessibilityReady = permState.accessibilityReady,
            overlayReady = permState.overlayReady,
            captureReady = permState.captureReady,
            ydkFileName = ydkFileName,
            ydkLength = DeckOverlayService.pendingYdkText?.length ?: 0,
        )
        val cfg = configState
        return withContext(Dispatchers.IO) {
            DiagnosticLogExporter.buildReport(
                env = env,
                config = cfg,
                memoryLogs = ExecutionControl.logs.value,
                persistedTail = ExecutionControl.readPersistentLogTail(400),
                logcatText = DiagnosticLogExporter.collectProcessLogcat(300),
            )
        }
    }

    private fun shareDiagnosticLogs() {
        lifecycleScope.launch {
            try {
                val report = buildDiagnosticReportAsync()
                val file = withContext(Dispatchers.IO) {
                    DiagnosticLogExporter.writeReportToCacheFile(this@MainActivity, report)
                }
                startActivity(DiagnosticLogExporter.createShareIntent(this@MainActivity, file))
            } catch (e: Exception) {
                Toast.makeText(this@MainActivity, "导出分享日志失败: ${e.message}", Toast.LENGTH_LONG).show()
            }
        }
    }

    private fun copyDiagnosticLogs() {
        lifecycleScope.launch {
            try {
                val report = buildDiagnosticReportAsync()
                DiagnosticLogExporter.copyToClipboard(this@MainActivity, report)
                Toast.makeText(
                    this@MainActivity,
                    "已复制完整诊断日志（${report.length} 字符）",
                    Toast.LENGTH_SHORT,
                ).show()
            } catch (e: Exception) {
                Toast.makeText(this@MainActivity, "复制日志失败: ${e.message}", Toast.LENGTH_LONG).show()
            }
        }
    }

    private fun queryDisplayName(uri: Uri): String? {
        return contentResolver.query(uri, null, null, null, null)?.use { c ->
            val idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
            if (idx >= 0 && c.moveToFirst()) c.getString(idx) else null
        }
    }
}

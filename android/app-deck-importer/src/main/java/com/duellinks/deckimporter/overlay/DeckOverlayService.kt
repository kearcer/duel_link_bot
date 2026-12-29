package com.duellinks.deckimporter.overlay

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.core.app.NotificationCompat
import com.duellinks.core.automation.AutomationRuntime
import com.duellinks.core.automation.ExecutionControl
import com.duellinks.core.automation.StopRequestedException
import com.duellinks.deckimporter.data.CardDatabase
import com.duellinks.deckimporter.data.ConfigStore
import com.duellinks.deckimporter.data.ImportConfig
import com.duellinks.deckimporter.data.OccupiedDecision
import com.duellinks.deckimporter.data.OccupiedSlotInfo
import com.duellinks.deckimporter.data.SkillMapper
import com.duellinks.deckimporter.engine.DeckImportRunner
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume

/**
 * Floating control bar + over-game Occupancy Confirmation Dialog (`TYPE_APPLICATION_OVERLAY`).
 * Lets the user start/pause/stop deck import and confirm occupied slots without leaving Duel Links.
 */
class DeckOverlayService : Service() {

    private lateinit var wm: WindowManager
    private lateinit var configStore: ConfigStore
    private lateinit var cardDb: CardDatabase
    private lateinit var skillMapper: SkillMapper
    private val mainHandler = Handler(Looper.getMainLooper())
    private val scope = CoroutineScope(
        SupervisorJob() + Dispatchers.Main.immediate + kotlinx.coroutines.CoroutineExceptionHandler { _, throwable ->
            val msg = "${throwable::class.java.simpleName}: ${throwable.message ?: "未捕获异常"}"
            ExecutionControl.logThrowable("Fatal", msg, throwable)
            ExecutionControl.markFinished("异常: ${(throwable.message ?: throwable::class.java.simpleName).take(24)}")
            mainHandler.post {
                Toast.makeText(this@DeckOverlayService, "悬浮窗异常: $msg", Toast.LENGTH_LONG).show()
            }
        },
    )

    private var barView: View? = null
    private var barParams: WindowManager.LayoutParams? = null
    private var statusTv: TextView? = null
    private var btnStartPause: Button? = null
    private var btnStop: Button? = null
    private var dialogView: View? = null

    private var importJob: Job? = null
    private var runtime: AutomationRuntime? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        ExecutionControl.initPersistentLog(java.io.File(filesDir, "logs/session.log"))
        wm = getSystemService(WINDOW_SERVICE) as WindowManager
        configStore = ConfigStore(this)
        cardDb = CardDatabase(this)
        skillMapper = SkillMapper(this)
        ensureChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_HIDE) {
            stopSelf()
            return START_NOT_STICKY
        }
        val notif = buildNotification("卡组导入悬浮控制栏运行中")
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(NOTIF_ID, notif)
        }

        if (barView == null) {
            showFloatingBar()
            observeSnapshot()
        }
        if (intent?.getBooleanExtra(EXTRA_AUTO_START, false) == true) {
            startImportNow()
        }
        return START_NOT_STICKY
    }

    private fun showFloatingBar() {
        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(8), dp(10), dp(8))
            background = GradientDrawable().apply {
                setColor(Color.parseColor("#E817212E"))
                cornerRadius = dp(12).toFloat()
                setStroke(dp(1), Color.parseColor("#38BDF8"))
            }
        }

        val headerRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val tv = TextView(this).apply {
            text = "DL 卡组导入器 · 就绪"
            setTextColor(Color.parseColor("#E8EFF8"))
            textSize = 12f
            maxLines = 2
        }
        statusTv = tv
        headerRow.addView(tv, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))

        val btnRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, dp(6), 0, 0)
        }

        val bStart = makeSmallBtn("开始导入", "#2672A8") {
            if (ExecutionControl.snapshot.value.running) {
                ExecutionControl.togglePause()
            } else {
                startImportNow()
            }
        }
        btnStartPause = bStart

        val bStop = makeSmallBtn("停止", "#C93838") {
            ExecutionControl.requestStop()
            importJob?.cancel(kotlinx.coroutines.CancellationException("用户手动停止"))
        }.apply { isEnabled = false; alpha = 0.45f }
        btnStop = bStop

        val bClose = makeSmallBtn("关闭", "#34465C") {
            if (ExecutionControl.snapshot.value.running) {
                ExecutionControl.requestStop()
                importJob?.cancel(kotlinx.coroutines.CancellationException("用户关闭悬浮窗"))
            }
            stopSelf()
        }

        btnRow.addView(bStart, LinearLayout.LayoutParams(0, dp(32), 1f).apply { marginEnd = dp(4) })
        btnRow.addView(bStop, LinearLayout.LayoutParams(0, dp(32), 0.7f).apply { marginEnd = dp(4) })
        btnRow.addView(bClose, LinearLayout.LayoutParams(0, dp(32), 0.65f))

        container.addView(headerRow)
        container.addView(btnRow)

        val params = WindowManager.LayoutParams(
            dp(215),
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.TOP or Gravity.END
            x = dp(6)
            y = dp(4)
        }

        // Allow dragging the floating bar by its header
        var downX = 0f; var downY = 0f; var initX = 0; var initY = 0
        headerRow.setOnTouchListener { _, ev ->
            when (ev.action) {
                MotionEvent.ACTION_DOWN -> {
                    downX = ev.rawX; downY = ev.rawY; initX = params.x; initY = params.y; true
                }
                MotionEvent.ACTION_MOVE -> {
                    params.x = (initX - (ev.rawX - downX).toInt()).coerceAtLeast(0)
                    params.y = (initY + (ev.rawY - downY).toInt()).coerceAtLeast(0)
                    try { wm.updateViewLayout(container, params) } catch (_: Exception) {}
                    true
                }
                else -> false
            }
        }

        wm.addView(container, params)
        barView = container
        barParams = params
    }

    private fun observeSnapshot() {
        scope.launch {
            ExecutionControl.snapshot.collectLatest { snap ->
                val prog = if (snap.progressTotal > 0) " (${snap.progressCurrent}/${snap.progressTotal})" else ""
                statusTv?.text = "${snap.statusText}$prog"
                btnStartPause?.text = when {
                    !snap.running -> "开始导入"
                    snap.paused -> "继续"
                    else -> "暂停"
                }
                btnStop?.isEnabled = snap.running
                btnStop?.alpha = if (snap.running) 1f else 0.45f
            }
        }
    }

    private fun startImportNow() {
        if (importJob?.isActive == true) return
        val cfg: ImportConfig = configStore.load()
        val ydkText = pendingYdkText
        if (cfg.source.isBlank() && ydkText.isNullOrBlank()) {
            Toast.makeText(this, "请先在主界面粘贴卡组链接或选择 .ydk 文件", Toast.LENGTH_SHORT).show()
            return
        }

        ExecutionControl.reset("准备开始导入...")
        val rt = AutomationRuntime()
        runtime = rt
        val runner = DeckImportRunner(rt, cardDb, skillMapper)

        importJob = scope.launch(Dispatchers.Default) {
            try {
                val res = runner.run(
                    config = cfg,
                    ydkFileText = ydkText,
                    onLaunchKonamiLink = { url ->
                        mainHandler.post {
                            try {
                                val intent = Intent(Intent.ACTION_VIEW, Uri.parse(url)).apply {
                                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                                }
                                startActivity(intent)
                            } catch (e: Exception) {
                                Toast.makeText(this@DeckOverlayService, "无法打开官方链接: ${e.message}", Toast.LENGTH_LONG).show()
                            }
                        }
                    },
                    onOccupiedPrompt = { info -> showOccupiedOverlayDialog(info) },
                    onPolicyPersisted = { newPolicy ->
                        configStore.updateOverwritePolicy(newPolicy)
                        ExecutionControl.log("DeckImport", "已更新默认覆盖策略为: ${newPolicy.label}")
                    },
                )
                val finalMsg = when (res.status) {
                    "official_link_launched" -> "已拉起官方链接导入"
                    "skipped_occupied" -> "槽位已占用，已保留原卡组"
                    else -> "完成 (${res.succeeded}/${res.totalUnique}种, 主${res.finalMain}/额${res.finalExtra})"
                }
                ExecutionControl.markFinished(finalMsg)
                mainHandler.post {
                    Toast.makeText(this@DeckOverlayService, finalMsg, Toast.LENGTH_LONG).show()
                }
            } catch (_: StopRequestedException) {
                ExecutionControl.log("DeckImport", "卡组导入已停止")
                ExecutionControl.markFinished("已手动停止")
            } catch (ce: kotlinx.coroutines.CancellationException) {
                if (ExecutionControl.isStopRequested()) {
                    ExecutionControl.log("DeckImport", "卡组导入已中止")
                    ExecutionControl.markFinished("已手动停止")
                } else {
                    val detail = ce.message ?: "任务被取消"
                    ExecutionControl.log("Error", detail)
                    ExecutionControl.markFinished("已取消: ${detail.take(22)}")
                }
            } catch (t: Throwable) {
                val errTitle = "${t::class.java.simpleName}: ${t.message ?: "导入异常"}"
                ExecutionControl.logThrowable("Error", errTitle, t)
                ExecutionControl.markFinished("失败: ${(t.message ?: t::class.java.simpleName).take(26)}")
                mainHandler.post {
                    Toast.makeText(this@DeckOverlayService, "导入失败: $errTitle", Toast.LENGTH_LONG).show()
                }
            } finally {
                rt.close()
                runtime = null
                if (ExecutionControl.snapshot.value.running) {
                    ExecutionControl.markFinished("已结束")
                }
            }
        }
    }

    private suspend fun showOccupiedOverlayDialog(info: OccupiedSlotInfo): OccupiedDecision =
        suspendCancellableCoroutine { cont ->
            mainHandler.post {
                dismissOccupiedDialog()
                val loc = if (info.useCurrentEditor) {
                    "当前已打开的卡组编辑页"
                } else {
                    "${info.character} · 第 ${info.slotIndex} 个卡组"
                }
                val root = LinearLayout(this).apply {
                    orientation = LinearLayout.VERTICAL
                    setPadding(dp(16), dp(14), dp(16), dp(14))
                    background = GradientDrawable().apply {
                        setColor(Color.parseColor("#F5182230"))
                        cornerRadius = dp(14).toFloat()
                        setStroke(dp(2), Color.parseColor("#F59E0B"))
                    }
                }
                root.addView(TextView(this).apply {
                    text = "⚠ 目标卡组槽位已被占用"
                    setTextColor(Color.parseColor("#F59E0B"))
                    textSize = 15f
                })
                root.addView(TextView(this).apply {
                    text = "目标位置：$loc\n现有卡组：${info.existingName}\n现有卡数：主卡组 ${info.mainCount} 张 / 额外卡组 ${info.extraCount} 张\n即将导入：${info.newName}"
                    setTextColor(Color.parseColor("#E8EFF8"))
                    textSize = 13f
                    setPadding(0, dp(8), 0, dp(10))
                })

                fun finish(dec: OccupiedDecision) {
                    dismissOccupiedDialog()
                    if (cont.isActive) cont.resume(dec)
                }

                val r1 = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
                r1.addView(
                    makeSmallBtn("覆盖本次", "#D97706") { finish(OccupiedDecision.OVERWRITE_ONCE) },
                    LinearLayout.LayoutParams(0, dp(38), 1f).apply { marginEnd = dp(6) },
                )
                r1.addView(
                    makeSmallBtn("跳过取消", "#34465C") { finish(OccupiedDecision.SKIP_ONCE) },
                    LinearLayout.LayoutParams(0, dp(38), 1f),
                )
                root.addView(r1)

                val r2 = LinearLayout(this).apply {
                    orientation = LinearLayout.HORIZONTAL
                    setPadding(0, dp(8), 0, 0)
                }
                r2.addView(
                    makeSmallBtn("始终覆盖(记住)", "#C93838") { finish(OccupiedDecision.ALWAYS_OVERWRITE) },
                    LinearLayout.LayoutParams(0, dp(36), 1f).apply { marginEnd = dp(6) },
                )
                r2.addView(
                    makeSmallBtn("始终不覆盖(记住)", "#243244") { finish(OccupiedDecision.NEVER_OVERWRITE) },
                    LinearLayout.LayoutParams(0, dp(36), 1f),
                )
                root.addView(r2)

                val params = WindowManager.LayoutParams(
                    dp(310),
                    WindowManager.LayoutParams.WRAP_CONTENT,
                    WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                    WindowManager.LayoutParams.FLAG_DIM_BEHIND,
                    PixelFormat.TRANSLUCENT,
                ).apply {
                    gravity = Gravity.CENTER
                    dimAmount = 0.45f
                }
                wm.addView(root, params)
                dialogView = root
            }
            cont.invokeOnCancellation {
                mainHandler.post { dismissOccupiedDialog() }
            }
        }

    private fun dismissOccupiedDialog() {
        dialogView?.let { v ->
            try { wm.removeView(v) } catch (_: Exception) {}
        }
        dialogView = null
    }

    private fun makeSmallBtn(label: String, bgHex: String, onClick: () -> Unit): Button {
        return Button(this).apply {
            text = label
            setTextColor(Color.WHITE)
            textSize = 11f
            isAllCaps = false
            setPadding(dp(4), 0, dp(4), 0)
            background = GradientDrawable().apply {
                setColor(Color.parseColor(bgHex))
                cornerRadius = dp(8).toFloat()
            }
            setOnClickListener { onClick() }
        }
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    private fun ensureChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val ch = NotificationChannel(CHANNEL_ID, "悬浮窗控制栏", NotificationManager.IMPORTANCE_LOW)
            getSystemService(NotificationManager::class.java).createNotificationChannel(ch)
        }
    }

    private fun buildNotification(text: String): Notification {
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_menu_manage)
            .setContentTitle("DL 卡组导入器")
            .setContentText(text)
            .setOngoing(true)
            .build()
    }

    override fun onDestroy() {
        if (ExecutionControl.snapshot.value.running) {
            ExecutionControl.requestStop()
        }
        importJob?.cancel()
        scope.cancel()
        dismissOccupiedDialog()
        barView?.let { try { wm.removeView(it) } catch (_: Exception) {} }
        barView = null
        super.onDestroy()
    }

    companion object {
        const val ACTION_SHOW = "com.duellinks.deckimporter.SHOW_OVERLAY"
        const val ACTION_HIDE = "com.duellinks.deckimporter.HIDE_OVERLAY"
        const val EXTRA_AUTO_START = "auto_start"
        private const val CHANNEL_ID = "duellinks_deck_overlay"
        private const val NOTIF_ID = 2002

        @Volatile
        var pendingYdkText: String? = null
    }
}

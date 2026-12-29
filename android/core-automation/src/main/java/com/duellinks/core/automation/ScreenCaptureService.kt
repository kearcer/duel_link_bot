package com.duellinks.core.automation

import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.util.DisplayMetrics
import android.view.WindowInsets
import android.view.WindowManager
import androidx.core.app.NotificationCompat
import kotlinx.coroutines.delay

/**
 * Foreground MediaProjection service (Android 10-15 compliant) that exposes on-demand full-screen Bitmap snapshots
 * without requiring Root or ADB.
 */
class ScreenCaptureService : Service() {

    private var mediaProjection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var imageReader: ImageReader? = null
    private var captureThread: HandlerThread? = null
    private var captureHandler: Handler? = null

    @Volatile
    private var latestBitmap: Bitmap? = null
    private val frameLock = Any()

    private var screenWidth = 1080
    private var screenHeight = 2400
    private var screenDpi = 420

    @Volatile
    var topSafeInsetPx: Int = 0
        private set

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        instance = this
        ensureChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val action = intent?.action
        if (action == ACTION_STOP) {
            releaseProjection()
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }

        val notif = buildNotification("屏幕识别服务运行中")
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION)
        } else {
            startForeground(NOTIF_ID, notif)
        }

        val resultCode = intent?.getIntExtra(EXTRA_RESULT_CODE, Activity.RESULT_CANCELED) ?: Activity.RESULT_CANCELED
        val data: Intent? = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            intent?.getParcelableExtra(EXTRA_DATA_INTENT, Intent::class.java)
        } else {
            @Suppress("DEPRECATION")
            intent?.getParcelableExtra(EXTRA_DATA_INTENT)
        }

        if (resultCode == Activity.RESULT_OK && data != null) {
            startProjection(resultCode, data)
        }
        return START_NOT_STICKY
    }

    private fun startProjection(resultCode: Int, data: Intent) {
        releaseProjection()
        val wm = getSystemService(Context.WINDOW_SERVICE) as WindowManager
        val dm = DisplayMetrics()
        @Suppress("DEPRECATION")
        wm.defaultDisplay.getRealMetrics(dm)
        screenWidth = dm.widthPixels.coerceAtLeast(360)
        screenHeight = dm.heightPixels.coerceAtLeast(640)
        screenDpi = dm.densityDpi.coerceAtLeast(160)
        topSafeInsetPx = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            try {
                val insets = wm.currentWindowMetrics.windowInsets
                val cutout = insets.getInsetsIgnoringVisibility(WindowInsets.Type.displayCutout()).top
                val status = insets.getInsetsIgnoringVisibility(WindowInsets.Type.statusBars()).top
                maxOf(cutout, status).coerceIn(0, screenHeight / 8)
            } catch (_: Throwable) {
                0
            }
        } else {
            0
        }

        val mgr = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        val proj = mgr.getMediaProjection(resultCode, data) ?: return
        mediaProjection = proj

        val thread = HandlerThread("dl-screen-capture").apply { start() }
        captureThread = thread
        val handler = Handler(thread.looper)
        captureHandler = handler

        proj.registerCallback(
            object : MediaProjection.Callback() {
                override fun onStop() {
                    releaseProjection()
                }
            },
            handler,
        )

        val reader = ImageReader.newInstance(screenWidth, screenHeight, PixelFormat.RGBA_8888, 2)
        imageReader = reader
        reader.setOnImageAvailableListener(
            { r ->
                val img = try {
                    r.acquireLatestImage()
                } catch (_: Exception) {
                    null
                } ?: return@setOnImageAvailableListener
                try {
                    val plane = img.planes[0]
                    val buffer = plane.buffer
                    val pixelStride = plane.pixelStride
                    val rowStride = plane.rowStride
                    val rowPadding = rowStride - pixelStride * screenWidth
                    val rawBmp = Bitmap.createBitmap(
                        screenWidth + rowPadding / pixelStride,
                        screenHeight,
                        Bitmap.Config.ARGB_8888,
                    )
                    rawBmp.copyPixelsFromBuffer(buffer)
                    val clean = if (rawBmp.width == screenWidth) {
                        rawBmp
                    } else {
                        val cropped = Bitmap.createBitmap(rawBmp, 0, 0, screenWidth, screenHeight)
                        rawBmp.recycle()
                        cropped
                    }
                    synchronized(frameLock) {
                        latestBitmap?.recycle()
                        latestBitmap = clean
                    }
                } catch (_: Exception) {
                    // Ignore transient frame drop
                } finally {
                    img.close()
                }
            },
            handler,
        )

        virtualDisplay = proj.createVirtualDisplay(
            "DuelLinksCapture",
            screenWidth,
            screenHeight,
            screenDpi,
            DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
            reader.surface,
            null,
            handler,
        )
        ExecutionControl.log("Capture", "录屏服务已就绪 (${screenWidth}x${screenHeight}, topInset=$topSafeInsetPx)")
    }

    suspend fun captureBitmapCopy(timeoutMs: Long = 2500L): Bitmap {
        val deadline = System.currentTimeMillis() + timeoutMs
        while (System.currentTimeMillis() < deadline) {
            synchronized(frameLock) {
                val cur = latestBitmap
                if (cur != null && !cur.isRecycled) {
                    return cur.copy(Bitmap.Config.ARGB_8888, false)
                }
            }
            delay(60L)
        }
        throw IllegalStateException("录屏服务尚未获取到画面，请重新授予「屏幕录制」权限")
    }

    private fun releaseProjection() {
        try { virtualDisplay?.release() } catch (_: Exception) {}
        virtualDisplay = null
        try { imageReader?.close() } catch (_: Exception) {}
        imageReader = null
        try { mediaProjection?.stop() } catch (_: Exception) {}
        mediaProjection = null
        try { captureThread?.quitSafely() } catch (_: Exception) {}
        captureThread = null
        captureHandler = null
        synchronized(frameLock) {
            latestBitmap?.recycle()
            latestBitmap = null
        }
    }

    override fun onDestroy() {
        releaseProjection()
        if (instance === this) instance = null
        super.onDestroy()
    }

    private fun ensureChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val ch = NotificationChannel(CHANNEL_ID, "画面识别服务", NotificationManager.IMPORTANCE_LOW)
            val nm = getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(ch)
        }
    }

    private fun buildNotification(text: String): Notification {
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_menu_camera)
            .setContentTitle("决斗链接卡组导入器")
            .setContentText(text)
            .setOngoing(true)
            .build()
    }

    companion object {
        const val ACTION_START = "com.duellinks.core.automation.START_CAPTURE"
        const val ACTION_STOP = "com.duellinks.core.automation.STOP_CAPTURE"
        const val EXTRA_RESULT_CODE = "result_code"
        const val EXTRA_DATA_INTENT = "data_intent"
        private const val CHANNEL_ID = "duellinks_capture"
        private const val NOTIF_ID = 2001

        @Volatile
        var instance: ScreenCaptureService? = null
            private set

        fun isReady(): Boolean = instance?.mediaProjection != null
    }
}

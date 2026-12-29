package com.duellinks.core.automation

import android.graphics.Bitmap

/**
 * High-level runtime facade combining MediaProjection capture, Accessibility gestures,
 * automatic 720x1280 viewport calibration, and offline ML Kit Chinese OCR.
 */
class AutomationRuntime(
    private val manualTopInsetPx: Int = 0,
    private val manualBottomInsetPx: Int = 0,
) {
    val ocr = OcrEngine()

    @Volatile
    var viewport: ViewportRect? = null
        private set

    private var consecutiveGestureRejects = 0
    private var consecutiveGestureTimeouts = 0

    fun ensureReady() {
        if (!BotAccessibilityService.isConnected()) {
            throw IllegalStateException("请先在系统设置中开启「无障碍服务」")
        }
        if (!ScreenCaptureService.isReady()) {
            throw IllegalStateException("请先点击「授权屏幕识别」开启录屏权限")
        }
    }

    suspend fun captureScreen(): Bitmap {
        ExecutionControl.checkControl()
        val svc = ScreenCaptureService.instance
            ?: throw IllegalStateException("屏幕识别服务未启动")
        val bmp = svc.captureBitmapCopy()
        if (viewport == null) {
            viewport = if (manualTopInsetPx > 0 || manualBottomInsetPx > 0) {
                ViewportMapper.computeDefault(bmp.width, bmp.height, manualTopInsetPx, manualBottomInsetPx)
            } else {
                val lum = PixelUtils.sampleRowMaxLuminance(bmp)
                ViewportMapper.detectFromRowLuminance(bmp.width, bmp.height, lum, svc.topSafeInsetPx)
            }
            val vp = viewport!!
            ExecutionControl.log(
                "Viewport",
                "已标定游戏视口: left=${vp.left}, top=${vp.top}, size=${vp.width}x${vp.height} (屏幕=${bmp.width}x${bmp.height})",
            )
        }
        return bmp
    }

    fun requireViewport(screen: Bitmap): ViewportRect {
        return viewport ?: ViewportMapper.computeDefault(screen.width, screen.height).also { viewport = it }
    }

    suspend fun tapBase(baseX: Int, baseY: Int, label: String, screen: Bitmap? = null) {
        ExecutionControl.checkControl()
        val svc = BotAccessibilityService.instance
            ?: throw IllegalStateException("无障碍服务未连接")
        val vp = viewport ?: screen?.let { requireViewport(it) }
            ?: throw IllegalStateException("尚未初始化视口")
        val sx = vp.baseToScreenX(baseX)
        val sy = vp.baseToScreenY(baseY)
        ExecutionControl.log("Click", "($baseX, $baseY) -> $label")
        var outcome = svc.tapWithResult(sx, sy)
        if (outcome == GestureOutcome.REJECTED) {
            ExecutionControl.interruptibleDelay(250L)
            outcome = svc.tapWithResult(sx, sy)
        }
        recordGestureOutcome(outcome, label)
    }

    suspend fun swipeBase(
        x1: Int,
        y1: Int,
        x2: Int,
        y2: Int,
        durationMs: Long = 420L,
        label: String = "",
        screen: Bitmap? = null,
    ) {
        ExecutionControl.checkControl()
        val svc = BotAccessibilityService.instance
            ?: throw IllegalStateException("无障碍服务未连接")
        val vp = viewport ?: screen?.let { requireViewport(it) }
            ?: throw IllegalStateException("尚未初始化视口")
        if (label.isNotEmpty()) {
            ExecutionControl.log("Swipe", "($x1,$y1)->($x2,$y2) [$label]")
        }
        var outcome = svc.swipeWithResult(
            vp.baseToScreenX(x1),
            vp.baseToScreenY(y1),
            vp.baseToScreenX(x2),
            vp.baseToScreenY(y2),
            durationMs,
        )
        if (outcome == GestureOutcome.REJECTED) {
            ExecutionControl.interruptibleDelay(250L)
            outcome = svc.swipeWithResult(
                vp.baseToScreenX(x1),
                vp.baseToScreenY(y1),
                vp.baseToScreenX(x2),
                vp.baseToScreenY(y2),
                durationMs,
            )
        }
        recordGestureOutcome(outcome, label.ifEmpty { "滑动" })
    }

    private fun recordGestureOutcome(outcome: GestureOutcome, actionLabel: String) {
        when (outcome) {
            GestureOutcome.COMPLETED -> {
                consecutiveGestureRejects = 0
                consecutiveGestureTimeouts = 0
            }
            GestureOutcome.CANCELLED -> {
                consecutiveGestureRejects = 0
            }
            GestureOutcome.TIMEOUT -> {
                consecutiveGestureTimeouts++
                if (consecutiveGestureTimeouts == 3) {
                    ExecutionControl.log(
                        "Accessibility",
                        "提示：连续 3 次手势回调超时（$actionLabel）。若游戏画面未响应点击，请在系统设置中重新关闭并开启「无障碍服务」，小米/澎湃 OS 请同时检查「游戏加速」防误触设置",
                    )
                }
            }
            GestureOutcome.REJECTED -> {
                consecutiveGestureRejects++
                if (consecutiveGestureRejects >= 4) {
                    throw IllegalStateException("无障碍手势连续被系统拒绝，请在系统设置中重新开关「无障碍服务」后再试")
                }
            }
        }
    }

    fun inputUnicodeText(text: String): Boolean {
        val svc = BotAccessibilityService.instance
            ?: throw IllegalStateException("无障碍服务未连接")
        return svc.inputUnicodeText(text)
    }

    suspend fun ocrCompactBase(screen: Bitmap, x1: Int, y1: Int, x2: Int, y2: Int, upscale: Int = 1): String {
        val vp = requireViewport(screen)
        val crop = PixelUtils.cropBaseBox(screen, vp, x1, y1, x2, y2)
        return try {
            ocr.recognizeCompactText(crop, upscale)
        } finally {
            crop.recycle()
        }
    }

    suspend fun ocrLinesBase(screen: Bitmap, x1: Int, y1: Int, x2: Int, y2: Int, upscale: Int = 1): List<OcrLine> {
        val vp = requireViewport(screen)
        val crop = PixelUtils.cropBaseBox(screen, vp, x1, y1, x2, y2)
        return try {
            val raw = ocr.recognizeLines(crop, upscale)
            val bw = (x2 - x1).toFloat()
            val bh = (y2 - y1).toFloat()
            val cw = crop.width.toFloat().coerceAtLeast(1f)
            val ch = crop.height.toFloat().coerceAtLeast(1f)
            // Convert crop pixel centers straight back into canonical 720x1280 coordinates!
            raw.map { line ->
                OcrLine(
                    text = line.text,
                    centerX = x1 + (line.centerX / cw) * bw,
                    centerY = y1 + (line.centerY / ch) * bh,
                )
            }
        } finally {
            crop.recycle()
        }
    }

    fun resetViewport() {
        viewport = null
    }

    fun close() {
        ocr.close()
    }
}

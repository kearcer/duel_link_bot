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
                ViewportMapper.detectFromRowLuminance(bmp.width, bmp.height, lum)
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
        svc.tap(sx, sy)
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
        svc.swipe(
            vp.baseToScreenX(x1),
            vp.baseToScreenY(y1),
            vp.baseToScreenX(x2),
            vp.baseToScreenY(y2),
            durationMs,
        )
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

package com.duellinks.core.automation

import kotlin.math.abs
import kotlin.math.roundToInt

/**
 * Maps canonical 720x1280 (9:16) Duel Links base coordinates to any physical Android screen.
 * Handles tall 20:9 / 21:9 phones (top/bottom letterbox or safe-area bars) and wider tablets (left/right pillarbox),
 * with optional auto-detection of black letterbox bars from a live screenshot.
 */
data class ViewportRect(
    val left: Int,
    val top: Int,
    val width: Int,
    val height: Int,
) {
    val right: Int get() = left + width
    val bottom: Int get() = top + height

    fun baseToScreenX(baseX: Int): Float = left + (baseX / BASE_WIDTH_F) * width
    fun baseToScreenY(baseY: Int): Float = top + (baseY / BASE_HEIGHT_F) * height

    fun baseBoxToScreen(x1: Int, y1: Int, x2: Int, y2: Int): IntArray {
        val sx1 = (left + (x1 / BASE_WIDTH_F) * width).roundToInt().coerceIn(0, right)
        val sy1 = (top + (y1 / BASE_HEIGHT_F) * height).roundToInt().coerceIn(0, bottom)
        val sx2 = (left + (x2 / BASE_WIDTH_F) * width).roundToInt().coerceIn(sx1 + 1, maxOf(sx1 + 1, right))
        val sy2 = (top + (y2 / BASE_HEIGHT_F) * height).roundToInt().coerceIn(sy1 + 1, maxOf(sy1 + 1, bottom))
        return intArrayOf(sx1, sy1, sx2, sy2)
    }

    companion object {
        const val BASE_WIDTH = 720
        const val BASE_HEIGHT = 1280
        const val BASE_WIDTH_F = 720f
        const val BASE_HEIGHT_F = 1280f
        const val BASE_ASPECT = 9f / 16f
    }
}

object ViewportMapper {
    /**
     * Computes a centered 9:16 viewport inside [screenWidth] x [screenHeight],
     * or returns the full screen when the screen aspect ratio is already close to 9:16.
     */
    fun computeDefault(
        screenWidth: Int,
        screenHeight: Int,
        manualTopInset: Int = 0,
        manualBottomInset: Int = 0,
    ): ViewportRect {
        val safeW = screenWidth.coerceAtLeast(1)
        val usableTop = manualTopInset.coerceIn(0, (screenHeight / 4).coerceAtLeast(0))
        val usableH = (screenHeight - usableTop - manualBottomInset.coerceAtLeast(0)).coerceAtLeast(1)
        val actualAspect = safeW.toFloat() / usableH.toFloat()

        // Already near 9:16 (within 3%) -> full usable frame
        if (abs(actualAspect - ViewportRect.BASE_ASPECT) <= 0.03f) {
            return ViewportRect(0, usableTop, safeW, usableH)
        }

        return if (actualAspect < ViewportRect.BASE_ASPECT) {
            // Tall phone (e.g. 1080x2400): Duel Links renders 9:16 centered vertically (or full width)
            val gameH = (safeW / ViewportRect.BASE_ASPECT).roundToInt().coerceAtMost(usableH)
            val topOffset = usableTop + (usableH - gameH) / 2
            ViewportRect(0, topOffset, safeW, gameH)
        } else {
            // Wide tablet / foldable: centered horizontally
            val gameW = (usableH * ViewportRect.BASE_ASPECT).roundToInt().coerceAtMost(safeW)
            val leftOffset = (safeW - gameW) / 2
            ViewportRect(leftOffset, usableTop, gameW, usableH)
        }
    }

    /**
     * Auto-detects solid dark letterbox bars at top/bottom of a full-screen RGB pixel row sample.
     * Falls back to [computeDefault] if Duel Links fills the whole screen (full-screen stretch mode).
     */
    fun detectFromRowLuminance(
        screenWidth: Int,
        screenHeight: Int,
        rowMaxLuminance: FloatArray,
        safeTopInsetPx: Int = 0,
    ): ViewportRect {
        if (rowMaxLuminance.size != screenHeight || screenHeight <= 100) {
            return computeDefault(screenWidth, screenHeight)
        }
        var firstBright = 0
        while (firstBright < screenHeight / 4 && rowMaxLuminance[firstBright] < 14f) {
            firstBright++
        }
        var lastBright = screenHeight - 1
        while (lastBright > screenHeight * 3 / 4 && rowMaxLuminance[lastBright] < 14f) {
            lastBright--
        }
        val detectedH = lastBright - firstBright + 1
        val expected9x16H = (screenWidth / ViewportRect.BASE_ASPECT).roundToInt()

        // If detected bright band matches ~9:16 well, lock to exact detected band
        if (detectedH in (expected9x16H * 0.90).roundToInt()..(expected9x16H * 1.12).roundToInt()) {
            return ViewportRect(0, firstBright, screenWidth, detectedH)
        }
        // If Duel Links renders edge-to-edge on a tall screen (no black bars), map active area below top cutout/status bar
        if (firstBright < screenHeight * 0.04 && (screenHeight - 1 - lastBright) < screenHeight * 0.04) {
            val actualAspect = screenWidth.toFloat() / screenHeight.toFloat()
            val validTopInset = safeTopInsetPx.coerceIn(0, screenHeight / 8)
            if (actualAspect < ViewportRect.BASE_ASPECT - 0.03f && validTopInset > 0) {
                return ViewportRect(0, validTopInset, screenWidth, screenHeight - validTopInset)
            }
            return ViewportRect(0, 0, screenWidth, screenHeight)
        }
        return computeDefault(screenWidth, screenHeight)
    }
}

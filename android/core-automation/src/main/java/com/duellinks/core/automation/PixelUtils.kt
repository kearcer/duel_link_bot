package com.duellinks.core.automation

import android.graphics.Bitmap
import android.graphics.Color
import kotlin.math.abs
import kotlin.math.sqrt

/**
 * Lightweight Bitmap vision primitives matching the PC Python/NumPy checks (720x1280 canonical coordinates).
 */
object PixelUtils {

    /**
     * Crops a rectangle expressed in 720x1280 base coordinates from a full-screen [bitmap] using [viewport].
     */
    fun cropBaseBox(bitmap: Bitmap, viewport: ViewportRect, x1: Int, y1: Int, x2: Int, y2: Int): Bitmap {
        val box = viewport.baseBoxToScreen(x1, y1, x2, y2)
        val sx1 = box[0].coerceIn(0, (bitmap.width - 1).coerceAtLeast(0))
        val sy1 = box[1].coerceIn(0, (bitmap.height - 1).coerceAtLeast(0))
        val w = (box[2] - sx1).coerceIn(1, (bitmap.width - sx1).coerceAtLeast(1))
        val h = (box[3] - sy1).coerceIn(1, (bitmap.height - sy1).coerceAtLeast(1))
        return Bitmap.createBitmap(bitmap, sx1, sy1, w, h)
    }

    /**
     * Resizes the active [viewport] area of [bitmap] to canonical 720x1280 for uniform pixel analysis.
     */
    fun toCanonical720x1280(bitmap: Bitmap, viewport: ViewportRect): Bitmap {
        val sub = if (viewport.left == 0 && viewport.top == 0 &&
            viewport.width == bitmap.width && viewport.height == bitmap.height
        ) {
            bitmap
        } else {
            val l = viewport.left.coerceIn(0, (bitmap.width - 1).coerceAtLeast(0))
            val t = viewport.top.coerceIn(0, (bitmap.height - 1).coerceAtLeast(0))
            val w = viewport.width.coerceIn(1, (bitmap.width - l).coerceAtLeast(1))
            val h = viewport.height.coerceIn(1, (bitmap.height - t).coerceAtLeast(1))
            Bitmap.createBitmap(bitmap, l, t, w, h)
        }
        return if (sub.width == ViewportRect.BASE_WIDTH && sub.height == ViewportRect.BASE_HEIGHT) {
            sub
        } else {
            Bitmap.createScaledBitmap(sub, ViewportRect.BASE_WIDTH, ViewportRect.BASE_HEIGHT, true)
        }
    }

    /**
     * Spatial standard deviation averaged across R, G, B channels (equivalent to `cell.std(axis=(0,1)).mean()`).
     * Avoids false positives on uniform colored backgrounds.
     */
    fun spatialStdMean(bitmap: Bitmap): Double {
        val w = bitmap.width
        val h = bitmap.height
        val n = w * h
        if (n <= 1) return 0.0
        val pixels = IntArray(n)
        bitmap.getPixels(pixels, 0, w, 0, 0, w, h)
        var sumR = 0.0
        var sumG = 0.0
        var sumB = 0.0
        var sqR = 0.0
        var sqG = 0.0
        var sqB = 0.0
        for (p in pixels) {
            val r = Color.red(p).toDouble()
            val g = Color.green(p).toDouble()
            val b = Color.blue(p).toDouble()
            sumR += r; sumG += g; sumB += b
            sqR += r * r; sqG += g * g; sqB += b * b
        }
        val mR = sumR / n; val mG = sumG / n; val mB = sumB / n
        val stdR = sqrt((sqR / n - mR * mR).coerceAtLeast(0.0))
        val stdG = sqrt((sqG / n - mG * mG).coerceAtLeast(0.0))
        val stdB = sqrt((sqB / n - mB * mB).coerceAtLeast(0.0))
        return (stdR + stdG + stdB) / 3.0
    }

    /**
     * Fraction of pixels satisfying [predicate](r, g, b).
     */
    inline fun pixelRatio(bitmap: Bitmap, predicate: (r: Int, g: Int, b: Int) -> Boolean): Double {
        val w = bitmap.width
        val h = bitmap.height
        val n = w * h
        if (n == 0) return 0.0
        val pixels = IntArray(n)
        bitmap.getPixels(pixels, 0, w, 0, 0, w, h)
        var hits = 0
        for (p in pixels) {
            if (predicate(Color.red(p), Color.green(p), Color.blue(p))) hits++
        }
        return hits.toDouble() / n.toDouble()
    }

    /**
     * Computes per-row fraction of pixels satisfying [predicate] in a canonical bitmap region.
     */
    inline fun rowRatios(
        canonical: Bitmap,
        x1: Int,
        y1: Int,
        x2: Int,
        y2: Int,
        predicate: (r: Int, g: Int, b: Int) -> Boolean,
    ): DoubleArray {
        val cx1 = x1.coerceIn(0, canonical.width - 1)
        val cx2 = x2.coerceIn(cx1 + 1, canonical.width)
        val cy1 = y1.coerceIn(0, canonical.height - 1)
        val cy2 = y2.coerceIn(cy1 + 1, canonical.height)
        val w = cx2 - cx1
        val h = cy2 - cy1
        val pixels = IntArray(w * h)
        canonical.getPixels(pixels, 0, w, cx1, cy1, w, h)
        val out = DoubleArray(h)
        for (row in 0 until h) {
            var hits = 0
            val offset = row * w
            for (col in 0 until w) {
                val p = pixels[offset + col]
                if (predicate(Color.red(p), Color.green(p), Color.blue(p))) hits++
            }
            out[row] = hits.toDouble() / w.toDouble()
        }
        return out
    }

    /**
     * Mean absolute RGB difference between two same-size bitmaps (used for scroll-end detection & patch deduplication).
     */
    fun meanAbsDiff(a: Bitmap, b: Bitmap): Double {
        if (a.width != b.width || a.height != b.height) return 255.0
        val n = a.width * a.height
        if (n == 0) return 0.0
        val pa = IntArray(n)
        val pb = IntArray(n)
        a.getPixels(pa, 0, a.width, 0, 0, a.width, a.height)
        b.getPixels(pb, 0, b.width, 0, 0, b.width, b.height)
        var sum = 0L
        for (i in 0 until n) {
            sum += abs(Color.red(pa[i]) - Color.red(pb[i])) +
                abs(Color.green(pa[i]) - Color.green(pb[i])) +
                abs(Color.blue(pa[i]) - Color.blue(pb[i]))
        }
        return sum.toDouble() / (n * 3.0)
    }

    /**
     * Normalized grayscale cross-correlation (like OpenCV TM_CCOEFF_NORMED) between two equal-sized bitmaps.
     */
    fun grayscaleCorr(a: Bitmap, b: Bitmap): Double {
        if (a.width != b.width || a.height != b.height) return 0.0
        val n = a.width * a.height
        if (n <= 1) return 0.0
        val pa = IntArray(n)
        val pb = IntArray(n)
        a.getPixels(pa, 0, a.width, 0, 0, a.width, a.height)
        b.getPixels(pb, 0, b.width, 0, 0, b.width, b.height)
        val ga = DoubleArray(n)
        val gb = DoubleArray(n)
        var meanA = 0.0
        var meanB = 0.0
        for (i in 0 until n) {
            val la = 0.299 * Color.red(pa[i]) + 0.587 * Color.green(pa[i]) + 0.114 * Color.blue(pa[i])
            val lb = 0.299 * Color.red(pb[i]) + 0.587 * Color.green(pb[i]) + 0.114 * Color.blue(pb[i])
            ga[i] = la; gb[i] = lb
            meanA += la; meanB += lb
        }
        meanA /= n; meanB /= n
        var num = 0.0
        var denA = 0.0
        var denB = 0.0
        for (i in 0 until n) {
            val da = ga[i] - meanA
            val db = gb[i] - meanB
            num += da * db
            denA += da * da
            denB += db * db
        }
        val den = sqrt(denA * denB)
        return if (den < 1e-6) 0.0 else (num / den)
    }

    /**
     * Estimates per-row max brightness across a full-screen screenshot for black-bar viewport detection.
     */
    fun sampleRowMaxLuminance(screen: Bitmap): FloatArray {
        val w = screen.width
        val h = screen.height
        val out = FloatArray(h)
        val stepX = (w / 48).coerceAtLeast(1)
        val rowBuf = IntArray(w)
        for (y in 0 until h) {
            screen.getPixels(rowBuf, 0, w, 0, y, w, 1)
            var mx = 0f
            var x = 0
            while (x < w) {
                val p = rowBuf[x]
                val lum = 0.299f * Color.red(p) + 0.587f * Color.green(p) + 0.114f * Color.blue(p)
                if (lum > mx) mx = lum
                x += stepX
            }
            out[y] = mx
        }
        return out
    }
}

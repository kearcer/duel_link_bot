package com.duellinks.deckimporter.engine

import android.graphics.Bitmap
import com.duellinks.core.automation.AutomationRuntime
import com.duellinks.core.automation.PixelUtils

data class DeckSlotInfo(
    val occupied: Boolean,
    val deckName: String,
    val mainCount: Int,
    val extraCount: Int,
    val hasCardArt: Boolean,
)

data class DeckEditorSlot(
    val index: Int, // 0..3
    val xc: Int,
    val yc: Int,
    val kind: String, // "empty_candidate" | "configured_candidate" | "none"
)

data class DeckEditorRow(
    val yTop: Int,
    val slots: List<DeckEditorSlot>,
)

data class WorldPickerRow(
    val yCenter: Int,
    val isCurrent: Boolean,
    val isUnlocked: Boolean,
    val logoPatch: Bitmap,
)

/**
 * Vision & OCR detectors in canonical 720x1280 coordinates (1:1 parity with PC `import_deck.py` / `duel_stages.py`).
 */
class DeckEditorVision(private val rt: AutomationRuntime) {

    suspend fun isSingleDeckEditor(screen: Bitmap): Boolean {
        val txt = rt.ocrCompactBase(screen, 15, 90, 235, 175, upscale = 1)
        return "主卡组" in txt || "额外卡组" in txt || "主卡組" in txt
    }

    suspend fun isDeckEditorListScreen(screen: Bitmap): Boolean {
        if (!hasBottomBackButton(screen)) return false
        val header = rt.ocrCompactBase(screen, 0, 0, 720, 220, upscale = 1)
        return ("卡组编辑" in header || "卡組編輯" in header) && "来源卡组" !in header && "目标卡组" !in header
    }

    fun hasBottomBackButton(screen: Bitmap): Boolean {
        val vp = rt.requireViewport(screen)
        val crop = PixelUtils.cropBaseBox(screen, vp, 15, 1190, 125, 1265)
        return try {
            val blue = PixelUtils.pixelRatio(crop) { r, g, b -> b > 120 && r < 60 }
            val white = PixelUtils.pixelRatio(crop) { r, g, b -> r > 200 && g > 200 && b > 200 }
            blue >= 0.18 && white >= 0.04
        } finally {
            crop.recycle()
        }
    }

    fun isWorldPickerOpen(screen: Bitmap): Boolean {
        if (!hasBottomBackButton(screen)) return false
        val vp = rt.requireViewport(screen)
        val bottom = PixelUtils.cropBaseBox(screen, vp, 180, 1160, 680, 1245)
        val midTop = PixelUtils.cropBaseBox(screen, vp, 60, 645, 660, 710)
        return try {
            PixelUtils.spatialStdMean(bottom) < 42.0 && PixelUtils.spatialStdMean(midTop) < 30.0
        } finally {
            bottom.recycle()
            midTop.recycle()
        }
    }

    suspend fun findCharacterHeaderY(screen: Bitmap): Int? {
        val lines = rt.ocrLinesBase(screen, 0, 20, 340, 220, upscale = 1)
        val hit = lines.firstOrNull { line ->
            val compact = line.text.replace(" ", "")
            "更换系列" in compact || "更換系列" in compact || "更换" in compact && "系列" in compact
        }
        return hit?.centerY?.toInt()
    }

    suspend fun isCharacterScreen(screen: Bitmap): Boolean {
        if (!hasBottomBackButton(screen) || isWorldPickerOpen(screen)) return false
        if (isDeckEditorListScreen(screen) || isSingleDeckEditor(screen)) return false

        // Primary: OCR top-left "更换系列" button (works on all aspect ratios & notch heights)
        if (findCharacterHeaderY(screen) != null) return true

        // Fallback: pixel heuristic across wider top band (9:16 and 20:9)
        val vp = rt.requireViewport(screen)
        val topPill = PixelUtils.cropBaseBox(screen, vp, 90, 45, 235, 160)
        val bottomBar = PixelUtils.cropBaseBox(screen, vp, 180, 1160, 680, 1245)
        return try {
            val pillBlue = PixelUtils.pixelRatio(topPill) { r, _, b -> b > 110 && r < 50 }
            pillBlue >= 0.08 && PixelUtils.spatialStdMean(bottomBar) >= 35.0
        } finally {
            topPill.recycle()
            bottomBar.recycle()
        }
    }

    suspend fun isMainPage(screen: Bitmap): Boolean {
        val txt = rt.ocrCompactBase(screen, 0, 1060, 720, 1280, upscale = 1)
        val hits = listOf("任务", "卡组", "角色", "主页", "传送门", "竞技场", "商店", "工作室", "关卡", "WORLD")
            .count { it in txt }
        if (hits >= 2) return true
        // Fallback: check top world switch pill on main page
        val topTxt = rt.ocrCompactBase(screen, 0, 0, 720, 220, upscale = 1)
        return "切换世界" in topTxt || ("宝石" in topTxt && !hasBottomBackButton(screen))
    }

    fun getCharacterBannerPatch(screen: Bitmap): Bitmap {
        val vp = rt.requireViewport(screen)
        val raw = PixelUtils.cropBaseBox(screen, vp, 15, 130, 400, 340)
        return Bitmap.createScaledBitmap(raw, 192, 70, true).also {
            if (it !== raw) raw.recycle()
        }
    }

    suspend fun readCharacterBannerText(screen: Bitmap): String {
        val txt = rt.ocrCompactBase(screen, 15, 125, 470, 390, upscale = 1)
        return txt.ifBlank { "未知角色" }
    }

    suspend fun readCharacterBioText(screen: Bitmap): String {
        return rt.ocrCompactBase(screen, 10, 420, 440, 820, upscale = 1)
    }

    suspend fun readDeckCounts(screen: Bitmap): Pair<Int?, Int?> {
        val numRegex = Regex("""\d+""")
        suspend fun parseBand(y1: Int, y2: Int): Int? {
            val tries = listOf(
                Triple(intArrayOf(145, y1, 222, y2), 3, true),
                Triple(intArrayOf(15, y1, 235, y2), 1, false),
                Triple(intArrayOf(15, y1, 235, y2), 2, false),
            )
            for ((box, up, _) in tries) {
                val txt = rt.ocrCompactBase(screen, box[0], box[1], box[2], box[3], upscale = up)
                val lastNum = numRegex.findAll(txt).lastOrNull()?.value?.toIntOrNull()
                if (lastNum != null) return lastNum
            }
            return null
        }
        return parseBand(92, 132) to parseBand(130, 172)
    }

    suspend fun readCurrentDeckName(screen: Bitmap): String {
        for (up in listOf(2, 1)) {
            val txt = rt.ocrCompactBase(screen, 55, 42, 560, 96, upscale = up).trim()
            if (txt.isNotEmpty()) return txt
        }
        return ""
    }

    suspend fun inspectCurrentDeckSlot(screen: Bitmap, fallbackName: String = ""): DeckSlotInfo {
        val (mOpt, eOpt) = readDeckCounts(screen)
        val deckName = readCurrentDeckName(screen).ifBlank { fallbackName.trim() }
        val vp = rt.requireViewport(screen)
        // Real card slot #1 inside upper deck grid (y=305..455, below trash/auto-build toolbar)
        val slot1 = PixelUtils.cropBaseBox(screen, vp, 28, 305, 118, 455)
        val hasArt = try {
            PixelUtils.spatialStdMean(slot1) >= 22.0
        } finally {
            slot1.recycle()
        }
        val m = mOpt ?: 0
        val e = eOpt ?: 0
        return DeckSlotInfo(
            occupied = (m > 0 || e > 0 || hasArt),
            deckName = deckName.ifBlank { "卡组" },
            mainCount = m,
            extraCount = e,
            hasCardArt = hasArt,
        )
    }

    fun isFilterBarExpanded(screen: Bitmap): Boolean {
        val vp = rt.requireViewport(screen)
        val crop = PixelUtils.cropBaseBox(screen, vp, 30, 940, 430, 980)
        return try {
            PixelUtils.pixelRatio(crop) { r, g, b -> r > 210 && g > 210 && b > 210 } >= 0.55
        } finally {
            crop.recycle()
        }
    }

    fun isImeBarOpen(screen: Bitmap): Boolean {
        val vp = rt.requireViewport(screen)
        val crop = PixelUtils.cropBaseBox(screen, vp, 565, 1195, 710, 1265)
        return try {
            PixelUtils.pixelRatio(crop) { r, g, b -> r > 230 && g > 230 && b > 230 } >= 0.70
        } finally {
            crop.recycle()
        }
    }

    /**
     * Dynamically locates (inputY, btnY) inside the 文字搜索 modal regardless of 0..N search history rows.
     */
    fun findSearchModalGeometry(screen: Bitmap): Pair<Int, Int> {
        val vp = rt.requireViewport(screen)
        val canonical = PixelUtils.toCanonical720x1280(screen, vp)
        try {
            val whiteIn = PixelUtils.rowRatios(canonical, 420, 360, 620, 660) { r, g, b ->
                r > 230 && g > 230 && b > 230
            }
            var inputY = 495
            var inRun = false
            var start = 0
            for (idx in whiteIn.indices) {
                val flag = whiteIn[idx] >= 0.70
                if (flag && !inRun) {
                    start = idx
                    inRun = true
                } else if (!flag && inRun) {
                    if ((idx - start) in 28..85) {
                        inputY = 360 + (start + idx) / 2
                        break
                    }
                    inRun = false
                }
            }

            val whiteFt = PixelUtils.rowRatios(canonical, 70, 640, 185, 980) { r, g, b ->
                r > 230 && g > 230 && b > 230
            }
            val ys = whiteFt.indices.filter { whiteFt[it] >= 0.70 }
            val btnY = if (ys.size >= 40) {
                640 + (ys.first() + ys.last()) / 2
            } else {
                findCenteredBlueButtonBand(canonical, 650, 960)?.let { (it.first + it.second) / 2 } ?: 817
            }
            return inputY to btnY
        } finally {
            if (canonical !== screen) canonical.recycle()
        }
    }

    fun findCenteredBlueButtonBand(canonical: Bitmap, y1: Int, y2: Int): Pair<Int, Int>? {
        val ratios = PixelUtils.rowRatios(canonical, 240, y1, 480, y2) { r, g, b ->
            b > 125 && (b - r) >= 45 && g < 185
        }
        var bestStart = -1
        var bestEnd = -1
        var curStart = -1
        for (i in ratios.indices) {
            if (ratios[i] >= 0.45) {
                if (curStart < 0) curStart = i
            } else if (curStart >= 0) {
                if (i - curStart > bestEnd - bestStart) {
                    bestStart = curStart
                    bestEnd = i - 1
                }
                curStart = -1
            }
        }
        if (curStart >= 0 && ratios.size - curStart > bestEnd - bestStart) {
            bestStart = curStart
            bestEnd = ratios.size - 1
        }
        return if (bestStart >= 0 && (bestEnd - bestStart) >= 24) {
            (y1 + bestStart) to (y1 + bestEnd)
        } else {
            null
        }
    }

    fun hasCardAtCell(screen: Bitmap, colIndex: Int): Boolean {
        val vp = rt.requireViewport(screen)
        val x1 = 20 + colIndex * 114
        val x2 = (x1 + 98).coerceAtMost(715)
        val cell = PixelUtils.cropBaseBox(screen, vp, x1, 755, x2, 910)
        return try {
            PixelUtils.spatialStdMean(cell) >= 18.0
        } finally {
            cell.recycle()
        }
    }

    fun hasNextDetailArrow(screen: Bitmap): Boolean {
        val vp = rt.requireViewport(screen)
        val arrow = PixelUtils.cropBaseBox(screen, vp, 685, 670, 718, 750)
        return try {
            PixelUtils.pixelRatio(arrow) { r, g, b -> r > 210 && g > 210 && b > 210 } >= 0.004
        } finally {
            arrow.recycle()
        }
    }

    suspend fun isCardDetailView(screen: Bitmap): Boolean {
        val txt = rt.ocrCompactBase(screen, 30, 165, 380, 225, upscale = 1)
        return "如何获得" in txt || "卡组列表" in txt || "如何獲得" in txt
    }

    suspend fun ocrDetailCardTitle(screen: Bitmap): String {
        return rt.ocrCompactBase(screen, 70, 260, 585, 342, upscale = 2)
    }

    fun findDeckEditorRows(screen: Bitmap, yMax: Int = 1135): List<DeckEditorRow> {
        val vp = rt.requireViewport(screen)
        val canonical = PixelUtils.toCanonical720x1280(screen, vp)
        try {
            val cyanLines = PixelUtils.rowRatios(canonical, 180, 230, 650, yMax.coerceAtMost(1135)) { r, g, b ->
                r < 110 && g > 165 && b > 175
            }
            val clusters = mutableListOf<MutableList<Int>>()
            for (i in cyanLines.indices) {
                if (cyanLines[i] > 0.55) {
                    val y = 230 + i
                    if (clusters.isEmpty() || y - clusters.last().last() > 8) {
                        clusters.add(mutableListOf(y))
                    } else {
                        clusters.last().add(y)
                    }
                }
            }
            val rows = mutableListOf<DeckEditorRow>()
            for (cl in clusters) {
                val y = cl.first()
                if (y + 148 > yMax + 20) continue
                val hasBottom = clusters.any { kotlin.math.abs(it.first() - (y + 152)) <= 10 }
                if (!hasBottom) continue
                val portrait = Bitmap.createBitmap(canonical, 25, y + 35, 85, 60)
                val pStd = try { PixelUtils.spatialStdMean(portrait) } finally { portrait.recycle() }
                if (pStd <= 20.0) continue

                val slots = listOf(242, 378, 514, 650).mapIndexed { idx, xc ->
                    val card = Bitmap.createBitmap(canonical, xc - 34, y + 12, 68, 92)
                    val tri = Bitmap.createBitmap(canonical, xc + 10, y + 4, 35, 34)
                    val dbox = Bitmap.createBitmap(canonical, xc - 52, y + 65, 37, 40)
                    val kind = try {
                        val redTri = PixelUtils.pixelRatio(tri) { r, g, b -> r > 175 && g < 65 && b < 65 }
                        val brown = PixelUtils.pixelRatio(card) { r, g, b -> r > b + 8 && r < 115 && g < 85 }
                        val cyanBox = PixelUtils.pixelRatio(dbox) { r, g, b -> b > 170 && g > 140 && r < 70 }
                        when {
                            redTri >= 0.15 && brown >= 0.35 && cyanBox >= 0.02 -> "empty_candidate"
                            cyanBox >= 0.02 -> "configured_candidate"
                            else -> "none"
                        }
                    } finally {
                        card.recycle(); tri.recycle(); dbox.recycle()
                    }
                    DeckEditorSlot(index = idx, xc = xc, yc = y + 70, kind = kind)
                }
                rows.add(DeckEditorRow(yTop = y, slots = slots))
            }
            return rows
        } finally {
            if (canonical !== screen) canonical.recycle()
        }
    }

    suspend fun inspectSlotLabel(screen: Bitmap, ry: Int, xc: Int): String {
        val x1 = (xc - 62).coerceAtLeast(160)
        val x2 = (xc + 62).coerceAtMost(715)
        val y2 = (ry + 152).coerceAtMost(1280)
        return rt.ocrCompactBase(screen, x1, ry + 114, x2, y2, upscale = 2)
    }

    fun findVisibleRow0CyanSlots(screen: Bitmap, ry: Int): List<Int> {
        val vp = rt.requireViewport(screen)
        val canonical = PixelUtils.toCanonical720x1280(screen, vp)
        try {
            val y1 = (ry + 65).coerceIn(0, 1270)
            val y2 = (ry + 105).coerceIn(y1 + 1, 1280)
            val strip = Bitmap.createBitmap(canonical, 185, y1, 530, y2 - y1)
            val w = strip.width
            val h = strip.height
            val pixels = IntArray(w * h)
            strip.getPixels(pixels, 0, w, 0, 0, w, h)
            strip.recycle()

            val clusters = mutableListOf<MutableList<Int>>()
            for (x in 0 until w) {
                var hits = 0
                for (row in 0 until h) {
                    val p = pixels[row * w + x]
                    val r = android.graphics.Color.red(p)
                    val g = android.graphics.Color.green(p)
                    val b = android.graphics.Color.blue(p)
                    if (b > 170 && g > 140 && r < 70) hits++
                }
                if (hits.toDouble() / h.toDouble() >= 0.05) {
                    val gx = 185 + x
                    if (clusters.isEmpty() || gx - clusters.last().last() > 28) {
                        clusters.add(mutableListOf(gx))
                    } else {
                        clusters.last().add(gx)
                    }
                }
            }
            return clusters.filter { it.size >= 6 }.map { ((it.first() + it.last()) / 2 + 34).coerceAtMost(695) }
        } finally {
            if (canonical !== screen) canonical.recycle()
        }
    }

    fun enumerateWorldPickerRows(screen: Bitmap): List<WorldPickerRow> {
        val vp = rt.requireViewport(screen)
        val canonical = PixelUtils.toCanonical720x1280(screen, vp)
        try {
            val h = 1145 - 665
            val w = 495 - 175
            val pixels = IntArray(w * h)
            canonical.getPixels(pixels, 0, w, 175, 665, w, h)

            val bands = mutableListOf<Pair<Int, Int>>()
            var start = -1
            for (row in 0 until h) {
                var bright = 0
                var high = 0
                val off = row * w
                for (col in 0 until w) {
                    val p = pixels[off + col]
                    val mx = maxOf(android.graphics.Color.red(p), android.graphics.Color.green(p), android.graphics.Color.blue(p))
                    if (mx > 120) bright++
                    if (mx > 130) high++
                }
                val isLogo = (bright.toDouble() / w >= 0.08) && (high.toDouble() / w >= 0.05)
                val y = 665 + row
                if (isLogo && start < 0) start = y
                else if (!isLogo && start >= 0) {
                    if (y - start >= 36) bands.add(start to (y - 1))
                    start = -1
                }
            }
            if (start >= 0 && 1145 - start >= 36) bands.add(start to 1144)

            return bands.map { (y1, y2) ->
                val ly1 = (y1 - 4).coerceAtLeast(660)
                val ly2 = (y2 + 4).coerceAtMost(1150)
                val logoRaw = Bitmap.createBitmap(canonical, 175, ly1, 320, (ly2 - ly1).coerceAtLeast(10))
                val logoScaled = Bitmap.createScaledBitmap(logoRaw, 160, 48, true)
                val brightRatio = PixelUtils.pixelRatio(logoRaw) { r, g, b -> maxOf(r, g, b) > 155 }
                logoRaw.recycle()

                val cy1 = (y1 - 6).coerceAtLeast(660)
                val cy2 = (y2 + 6).coerceAtMost(1150)
                val chk = Bitmap.createBitmap(canonical, 35, cy1, 90, (cy2 - cy1).coerceAtLeast(10))
                val isCur = try {
                    PixelUtils.pixelRatio(chk) { r, g, b -> r > 200 && g > 160 && b < 80 } >= 0.04
                } finally {
                    chk.recycle()
                }
                WorldPickerRow(
                    yCenter = (y1 + y2) / 2,
                    isCurrent = isCur,
                    isUnlocked = brightRatio >= 0.10,
                    logoPatch = logoScaled,
                )
            }
        } finally {
            if (canonical !== screen) canonical.recycle()
        }
    }
}

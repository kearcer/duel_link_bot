package com.duellinks.deckimporter.engine

import android.graphics.Bitmap
import com.duellinks.core.automation.AutomationRuntime
import com.duellinks.core.automation.ExecutionControl
import com.duellinks.core.automation.PixelUtils

data class NavigationResult(
    val characterLabel: String,
    val listLabel: String,
)

/**
 * Navigates from anywhere in Duel Links to any target World -> Character -> 1-based Deck Slot (1..12).
 */
class CharacterNavigator(
    private val rt: AutomationRuntime,
    private val vision: DeckEditorVision,
) {
    private data class WorldEntry(
        val worldName: String,
        val scrollSteps: Int,
        val yCenter: Int,
        val isCurrent: Boolean,
        val isUnlocked: Boolean,
    )

    suspend fun navigateToCharacterDeckSlot(
        world: String,
        character: String,
        slotIndex: Int,
    ): NavigationResult {
        val normWorld = CharacterCatalog.normalizeWorldName(world)
        val charClean = character.trim()

        ensureCharacterScreen()

        if (charClean.isEmpty() || normWorld == "CURRENT") {
            val scr = rt.captureScreen()
            val label = try {
                vision.readCharacterBannerText(scr).takeIf { it != "未知角色" } ?: "当前人物"
            } finally {
                scr.recycle()
            }
            ExecutionControl.log("DeckImport", "使用当前人物 [$label]，打开第 $slotIndex 个卡组")
            val listLbl = openCharacterDeckSlot(slotIndex, label)
            return NavigationResult(label, listLbl)
        }

        val resolvedName = selectCharacter(charClean, normWorld)
        val listLbl = openCharacterDeckSlot(slotIndex, resolvedName)
        return NavigationResult(resolvedName, listLbl)
    }

    private suspend fun ensureCharacterScreen() {
        var cur = rt.captureScreen()
        try {
            if (vision.isCharacterScreen(cur)) return
        } finally {
            cur.recycle()
        }

        // Return to Main Page cleanly via bottom Back/Home buttons
        var onMain = false
        for (step in 0 until 8) {
            ExecutionControl.checkControl()
            cur = rt.captureScreen()
            try {
                if (vision.isCharacterScreen(cur)) {
                    ExecutionControl.log("Nav", "第 ${step + 1} 步已位于角色界面")
                    return
                }
                if (vision.isMainPage(cur)) {
                    ExecutionControl.log("Nav", "第 ${step + 1} 步检测到游戏主界面")
                    onMain = true
                    break
                }
                val isDeckList = vision.isDeckEditorListScreen(cur)
                val hasBack = vision.hasBottomBackButton(cur)
                ExecutionControl.log(
                    "Nav",
                    "定位步骤 ${step + 1}/8: isDeckList=$isDeckList hasBack=$hasBack",
                )
                if (isDeckList) {
                    rt.tapBase(660, 1236, "返回主页(Home)", cur)
                } else if (hasBack) {
                    rt.tapBase(60, 1230, "返回上一级", cur)
                } else {
                    rt.tapBase(360, 1155, "关闭弹窗", cur)
                }
            } finally {
                cur.recycle()
            }
            ExecutionControl.interruptibleDelay(1600L)
        }
        if (!onMain) {
            cur = rt.captureScreen()
            try {
                if (vision.isCharacterScreen(cur)) return
            } finally {
                cur.recycle()
            }
        }

        // Open Character Screen from Main Page bottom-right character icon (635, 1150)
        rt.tapBase(635, 1150, "打开角色界面")
        for (i in 0 until 15) {
            ExecutionControl.interruptibleDelay(700L)
            val s = rt.captureScreen()
            val ok = try { vision.isCharacterScreen(s) } finally { s.recycle() }
            if (ok) {
                ExecutionControl.log("Nav", "已进入角色界面")
                return
            }
            if (i == 6) {
                val chk = rt.captureScreen()
                val stillMain = try { vision.isMainPage(chk) } finally { chk.recycle() }
                if (stillMain) {
                    rt.tapBase(635, 1150, "重试打开角色界面")
                }
            }
        }
        throw IllegalStateException("未能打开角色界面，请确认决斗链接处于主界面或角色界面")
    }

    private suspend fun collectWorldPickerRows(stopAtWorld: String = ""): List<WorldEntry> {
        val scr = rt.captureScreen()
        val alreadyOpen: Boolean
        val headerY: Int
        try {
            alreadyOpen = vision.isWorldPickerOpen(scr)
            headerY = if (!alreadyOpen) (vision.findCharacterHeaderY(scr) ?: 75) else 75
        } finally {
            scr.recycle()
        }
        if (!alreadyOpen) {
            rt.tapBase(135, headerY, "打开世界选择(更换系列)")
            var opened = false
            for (i in 0 until 10) {
                ExecutionControl.interruptibleDelay(700L)
                val c = rt.captureScreen()
                opened = try { vision.isWorldPickerOpen(c) } finally { c.recycle() }
                if (opened) break
            }
            if (!opened) throw IllegalStateException("未能打开「更换系列」世界选择面板")
        }

        // Scroll cleanly to top first
        for (i in 0 until 3) {
            val prev = rt.captureScreen()
            val prevBody = cropWorldBody(prev)
            prev.recycle()
            rt.swipeBase(360, 720, 360, 1080, 350L, "滚回世界列表顶部")
            ExecutionControl.interruptibleDelay(600L)
            val nxt = rt.captureScreen()
            val nxtBody = cropWorldBody(nxt)
            nxt.recycle()
            val diff = PixelUtils.meanAbsDiff(prevBody, nxtBody)
            prevBody.recycle(); nxtBody.recycle()
            if (diff < 1.5) break
        }

        val ordered = mutableListOf<WorldEntry>()
        val seenPatches = mutableListOf<Bitmap>()
        val stopUpper = stopAtWorld.trim().uppercase()

        try {
            for (scrollSteps in 0 until 6) {
                ExecutionControl.checkControl()
                val cur = rt.captureScreen()
                val visible = try { vision.enumerateWorldPickerRows(cur) } finally { cur.recycle() }
                for (row in visible) {
                    val dup = seenPatches.any { PixelUtils.grayscaleCorr(it, row.logoPatch) >= 0.88 }
                    if (dup) {
                        row.logoPatch.recycle()
                        continue
                    }
                    seenPatches.add(row.logoPatch)
                    val idx = ordered.size
                    val name = CharacterCatalog.WORLD_ORDER.getOrElse(idx) { "WORLD_${idx + 1}" }
                    ordered.add(WorldEntry(name, scrollSteps, row.yCenter, row.isCurrent, row.isUnlocked))
                }
                if (stopUpper.isNotEmpty() && ordered.any { it.worldName.equals(stopUpper, ignoreCase = true) }) {
                    break
                }
                val prev = rt.captureScreen()
                val prevBody = cropWorldBody(prev)
                prev.recycle()
                rt.swipeBase(360, 1020, 360, 720, 380L, "向下滚动世界列表")
                ExecutionControl.interruptibleDelay(750L)
                val nxt = rt.captureScreen()
                val nxtBody = cropWorldBody(nxt)
                nxt.recycle()
                val diff = PixelUtils.meanAbsDiff(prevBody, nxtBody)
                prevBody.recycle(); nxtBody.recycle()
                if (diff < 1.5) break
            }
        } finally {
            seenPatches.forEach { it.recycle() }
        }
        return ordered
    }

    private fun cropWorldBody(screen: Bitmap): Bitmap {
        val vp = rt.requireViewport(screen)
        return PixelUtils.cropBaseBox(screen, vp, 175, 665, 495, 1145)
    }

    private suspend fun selectWorld(targetWorld: String) {
        val norm = CharacterCatalog.normalizeWorldName(targetWorld)
        if (norm.isEmpty() || norm == "CURRENT") return
        ExecutionControl.updateStatus("切换世界: $norm")
        val worlds = collectWorldPickerRows(stopAtWorld = norm)
        val match = worlds.firstOrNull { it.worldName.equals(norm, ignoreCase = true) }
        if (match == null) {
            rt.tapBase(60, 1225, "关闭世界选择")
            ExecutionControl.interruptibleDelay(800L)
            throw IllegalStateException("未在世界列表中找到 [$norm]")
        }
        if (!match.isUnlocked) {
            rt.tapBase(60, 1225, "关闭世界选择")
            ExecutionControl.interruptibleDelay(800L)
            throw IllegalStateException("目标世界 [$norm] 尚未解锁")
        }
        if (match.isCurrent) {
            ExecutionControl.log("DeckImport", "当前已处于目标世界 [$norm]")
            rt.tapBase(60, 1225, "保持当前世界")
            ExecutionControl.interruptibleDelay(800L)
            return
        }
        // Re-scroll to top then step down `match.scrollSteps`
        for (i in 0 until 3) {
            rt.swipeBase(360, 720, 360, 1080, 350L)
            ExecutionControl.interruptibleDelay(550L)
        }
        repeat(match.scrollSteps) {
            rt.swipeBase(360, 1020, 360, 720, 380L)
            ExecutionControl.interruptibleDelay(750L)
        }
        rt.tapBase(360, match.yCenter, "选择世界:$norm")
        for (i in 0 until 12) {
            ExecutionControl.interruptibleDelay(800L)
            val s = rt.captureScreen()
            val ok = try { vision.isCharacterScreen(s) } finally { s.recycle() }
            if (ok) return
        }
        throw IllegalStateException("切换至世界 [$norm] 超时")
    }

    private suspend fun selectCharacter(characterName: String, normWorldHint: String): String {
        val profile = CharacterCatalog.resolveProfile(characterName, normWorldHint)
        val effectiveWorld = normWorldHint.ifEmpty { profile?.world ?: "" }

        if (effectiveWorld.isEmpty()) {
            val cur = rt.captureScreen()
            val (ok, dbg) = try {
                CharacterCatalog.matchesCharacterText(
                    vision.readCharacterBannerText(cur),
                    vision.readCharacterBioText(cur),
                    characterName,
                    profile,
                )
            } finally {
                cur.recycle()
            }
            if (ok) {
                ExecutionControl.log("DeckImport", "当前人物已命中 [$characterName] ($dbg)")
                return profile?.name ?: characterName
            }
        } else if (effectiveWorld != "CURRENT") {
            selectWorld(effectiveWorld)
        }

        ExecutionControl.updateStatus("查找人物: $characterName")
        val found = scanCurrentWorldForCharacter(characterName, profile)
        if (found != null) return found

        throw IllegalStateException("未能在目标世界找到人物 [$characterName]，请确认人物已解锁或核对世界选择")
    }

    private suspend fun scanCurrentWorldForCharacter(
        characterName: String,
        profile: CharacterProfile?,
    ): String? {
        val seenPatches = mutableListOf<Bitmap>()
        val slotsX = listOf(255, 395, 535, 665)
        try {
            for (swipeIdx in 0 until 16) {
                ExecutionControl.checkControl()
                val candidates = listOf<Int?>(null) + slotsX
                var newInWindow = false
                for (tapX in candidates) {
                    ExecutionControl.checkControl()
                    if (tapX != null) {
                        rt.tapBase(tapX, 1200, "查看角色槽($tapX)")
                        ExecutionControl.interruptibleDelay(700L)
                    }
                    val scr = rt.captureScreen()
                    try {
                        if (!vision.isCharacterScreen(scr)) continue
                        val patch = vision.getCharacterBannerPatch(scr)
                        if (seenPatches.any { PixelUtils.grayscaleCorr(it, patch) >= 0.92 }) {
                            patch.recycle()
                            continue
                        }
                        seenPatches.add(patch)
                        newInWindow = true

                        val banner = vision.readCharacterBannerText(scr)
                        val bio = vision.readCharacterBioText(scr)
                        val (ok, dbg) = CharacterCatalog.matchesCharacterText(banner, bio, characterName, profile)
                        ExecutionControl.log("DeckImport", "检查角色 #${seenPatches.size}: $dbg -> $ok")
                        if (ok) return profile?.name ?: characterName
                    } finally {
                        scr.recycle()
                    }
                }
                if (!newInWindow && swipeIdx > 0) break

                val prev = rt.captureScreen()
                val prevStrip = PixelUtils.cropBaseBox(prev, rt.requireViewport(prev), 150, 1155, 705, 1250)
                prev.recycle()
                rt.swipeBase(595, 1200, 180, 1200, 420L, "滚动角色列表")
                ExecutionControl.interruptibleDelay(750L)
                val nxt = rt.captureScreen()
                val nxtStrip = PixelUtils.cropBaseBox(nxt, rt.requireViewport(nxt), 150, 1155, 705, 1250)
                nxt.recycle()
                val diff = PixelUtils.meanAbsDiff(prevStrip, nxtStrip)
                prevStrip.recycle(); nxtStrip.recycle()
                if (diff < 2.0) break
            }
        } finally {
            seenPatches.forEach { it.recycle() }
        }
        return null
    }

    private suspend fun openCharacterDeckSlot(slotIndex: Int, charLabel: String): String {
        if (slotIndex !in 1..12) throw IllegalArgumentException("卡组槽位号需为 1~12")
        ExecutionControl.updateStatus("打开 $charLabel 第 $slotIndex 个卡组")
        val curChar = rt.captureScreen()
        val headerY = try { vision.findCharacterHeaderY(curChar) ?: 68 } finally { curChar.recycle() }
        rt.tapBase(290, headerY, "打开[$charLabel]卡组编辑器")

        var editorScreen: Bitmap? = null
        for (i in 0 until 15) {
            ExecutionControl.interruptibleDelay(750L)
            val c = rt.captureScreen()
            if (vision.isDeckEditorListScreen(c) && vision.findDeckEditorRows(c, 1140).isNotEmpty()) {
                editorScreen = c
                break
            }
            c.recycle()
        }
        var deScr = editorScreen ?: throw IllegalStateException("未能打开卡组编辑器")

        val tapX: Int
        val tapY: Int
        val listLabel: String
        try {
            val rows = vision.findDeckEditorRows(deScr, 1140)
            val row0 = rows.firstOrNull() ?: throw IllegalStateException("卡组编辑器未检测到人物行")
            val ry = row0.yTop
            val yc = ry + 70
            if (slotIndex <= 4) {
                val sl = row0.slots[slotIndex - 1]
                if (sl.kind == "none") {
                    val unlocked = row0.slots.count { it.kind != "none" }
                    throw IllegalStateException("人物 [$charLabel] 的第 $slotIndex 个卡组槽位尚未解锁（当前可见已解锁 $unlocked 个）")
                }
                tapX = sl.xc
                tapY = sl.yc
                listLabel = vision.inspectSlotLabel(deScr, ry, tapX)
            } else {
                if (row0.slots[3].kind == "none") {
                    val unlocked = row0.slots.count { it.kind != "none" }
                    throw IllegalStateException("人物 [$charLabel] 的第 $slotIndex 个卡组槽位尚未解锁（当前仅解锁 $unlocked 个）")
                }
                val extra = slotIndex - 4
                for (s in 1..extra) {
                    rt.swipeBase(560, yc, 424, yc, 420L, "横向滑动卡组槽位($s/$extra)")
                    ExecutionControl.interruptibleDelay(650L)
                }
                deScr.recycle()
                deScr = rt.captureScreen()
                val rowsAfter = vision.findDeckEditorRows(deScr, 1140)
                val r0After = rowsAfter.firstOrNull() ?: throw IllegalStateException("横向滑动后未识别到人物行")
                val centers = vision.findVisibleRow0CyanSlots(deScr, r0After.yTop)
                if (centers.isEmpty()) throw IllegalStateException("第 $slotIndex 个卡组槽位尚未解锁或超出范围")
                tapX = centers.last()
                tapY = r0After.yTop + 70
                listLabel = vision.inspectSlotLabel(deScr, r0After.yTop, tapX)
            }
        } finally {
            deScr.recycle()
        }

        ExecutionControl.log("DeckImport", "进入 [$charLabel] 第 $slotIndex 个卡组 (x=$tapX, y=$tapY, 标签='$listLabel')")
        rt.tapBase(tapX, tapY, "打开第${slotIndex}个卡组")
        for (i in 0 until 15) {
            ExecutionControl.interruptibleDelay(700L)
            val c = rt.captureScreen()
            val ok = try { vision.isSingleDeckEditor(c) } finally { c.recycle() }
            if (ok) return listLabel
        }
        throw IllegalStateException("点击第 $slotIndex 个卡组后未能进入单卡组编辑界面")
    }
}

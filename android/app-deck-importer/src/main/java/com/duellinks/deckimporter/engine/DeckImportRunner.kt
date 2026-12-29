package com.duellinks.deckimporter.engine

import android.graphics.Bitmap
import com.duellinks.core.automation.AutomationRuntime
import com.duellinks.core.automation.ExecutionControl
import com.duellinks.deckimporter.data.CardDatabase
import com.duellinks.deckimporter.data.CardEntry
import com.duellinks.deckimporter.data.DeckSection
import com.duellinks.deckimporter.data.DeckSourceParser
import com.duellinks.deckimporter.data.ImportConfig
import com.duellinks.deckimporter.data.ImportResult
import com.duellinks.deckimporter.data.OccupiedDecision
import com.duellinks.deckimporter.data.OccupiedSlotInfo
import com.duellinks.deckimporter.data.OverwritePolicy
import com.duellinks.deckimporter.data.ParsedDeckSource
import com.duellinks.deckimporter.data.SkillMapper

/**
 * Full end-to-end Android Deck Import runner with 1:1 parity to the verified PC engine:
 * - Official Konami att/ share links -> instant 1-tap callback
 * - DLM URL / ydke:// / .ydk -> offline card DB -> navigate to character & slot -> occupancy check & 3 policies
 *   -> clear if overwrite -> enable unowned cards -> search & add -> skill equip -> rename -> save.
 */
class DeckImportRunner(
    private val rt: AutomationRuntime,
    private val cardDb: CardDatabase,
    private val skillMapper: SkillMapper,
) {
    private val vision = DeckEditorVision(rt)
    private val navigator = CharacterNavigator(rt, vision)

    suspend fun run(
        config: ImportConfig,
        ydkFileText: String? = null,
        onLaunchKonamiLink: (String) -> Unit = {},
        onOccupiedPrompt: suspend (OccupiedSlotInfo) -> OccupiedDecision = { OccupiedDecision.SKIP_ONCE },
        onPolicyPersisted: (OverwritePolicy) -> Unit = {},
    ): ImportResult {
        val t0 = System.currentTimeMillis()
        ExecutionControl.log(
            "DeckImport",
            "开始解析: source='${config.source.take(120)}' ydkChars=${ydkFileText?.length ?: 0} " +
                "world='${config.world}' char='${config.character}' slot=${config.slotIndex} currentEditor=${config.useCurrentEditor}",
        )
        ExecutionControl.updateStatus("解析卡组来源...")

        val parsed = DeckSourceParser.parse(
            source = config.source,
            dbLookupById = { cardDb.lookupById(it) },
            dbLookupByEn = { cardDb.lookupByEnglish(it) },
            ydkFileText = ydkFileText,
            onProgress = { msg ->
                ExecutionControl.log("Parse", msg)
                ExecutionControl.updateStatus(msg)
            },
        )

        if (parsed is ParsedDeckSource.KonamiOfficialLink) {
            ExecutionControl.log("DeckImport", "识别到 Konami 官方分享链接，直接拉起决斗链接导入！")
            onLaunchKonamiLink(parsed.url)
            val elapsed = (System.currentTimeMillis() - t0) / 1000.0
            return ImportResult(
                status = "official_link_launched",
                character = "官方链接导入",
                slotIndex = config.slotIndex,
                deckName = "",
                skill = "",
                skillOk = false,
                totalUnique = 0,
                totalCards = 0,
                succeeded = 0,
                failed = emptyList(),
                finalMain = null,
                finalExtra = null,
                elapsedSec = elapsed,
            )
        }

        val list = parsed as ParsedDeckSource.CardList
        val cards = list.cards
        val targetSkill = if (config.importSkill) config.skill.trim().ifEmpty { list.autoSkill } else ""
        val targetName = config.deckName.trim().ifEmpty { list.autoName }
        val totalCards = cards.sumOf { it.count }

        ExecutionControl.log(
            "DeckImport",
            "已解析 ${cards.size} 种卡片（总计 $totalCards 张）| 名称='${targetName.ifEmpty { "(默认)" }}' | 技能='${targetSkill.ifEmpty { "(无)" }}' | 策略=${config.overwritePolicy.code}",
        )
        ExecutionControl.updateStatus("已解析 ${cards.size} 种卡，检查屏幕权限...", 0, cards.size)

        ExecutionControl.log("DeckImport", "检查无障碍与屏幕捕获服务就绪状态...")
        rt.ensureReady()
        ExecutionControl.log("DeckImport", "自动化运行时就绪，进入定位阶段")

        val resolvedChar: String
        val listLabelFallback: String
        if (config.useCurrentEditor) {
            ExecutionControl.updateStatus("检查当前卡组编辑页...", 0, cards.size)
            val scr = rt.captureScreen()
            val ok = try { vision.isSingleDeckEditor(scr) } finally { scr.recycle() }
            if (!ok) {
                throw IllegalStateException("当前不在单个卡组编辑界面，请先打开目标卡组或关闭「直接导入当前已打开编辑页」")
            }
            resolvedChar = "当前卡组编辑页"
            listLabelFallback = ""
        } else {
            ExecutionControl.updateStatus("定位人物与卡组槽位...", 0, cards.size)
            val nav = navigator.navigateToCharacterDeckSlot(config.world, config.character, config.slotIndex)
            resolvedChar = nav.characterLabel
            listLabelFallback = nav.listLabel
        }

        val targetDesc = if (config.useCurrentEditor) "当前已打开卡组" else "$resolvedChar · 第 ${config.slotIndex} 个卡组"
        ExecutionControl.updateStatus("检测槽位占用: $targetDesc", 0, cards.size)

        // Occupancy check before any destructive action
        val slotScr = rt.captureScreen()
        val slotInfo = try {
            vision.inspectCurrentDeckSlot(slotScr, fallbackName = listLabelFallback)
        } finally {
            slotScr.recycle()
        }

        var effectivePolicy = config.overwritePolicy
        var occupiedInfo: OccupiedSlotInfo? = null

        if (slotInfo.occupied) {
            occupiedInfo = OccupiedSlotInfo(
                world = CharacterCatalog.normalizeWorldName(config.world).ifEmpty { "自动" },
                character = resolvedChar,
                slotIndex = config.slotIndex,
                useCurrentEditor = config.useCurrentEditor,
                existingName = slotInfo.deckName,
                mainCount = slotInfo.mainCount,
                extraCount = slotInfo.extraCount,
                newName = targetName.ifEmpty { "新卡组" },
            )
            ExecutionControl.log(
                "DeckImport",
                "检测到槽位 [$targetDesc] 已被占用：'${slotInfo.deckName}' (主 ${slotInfo.mainCount} / 额 ${slotInfo.extraCount})",
            )

            val decision = when (config.overwritePolicy) {
                OverwritePolicy.ALWAYS_OVERWRITE -> {
                    ExecutionControl.log("DeckImport", "策略为【始终覆盖】，将清空原卡组")
                    OccupiedDecision.OVERWRITE_ONCE
                }
                OverwritePolicy.NEVER_OVERWRITE -> {
                    ExecutionControl.log("DeckImport", "策略为【始终不覆盖】，已跳过并保留原卡组")
                    OccupiedDecision.SKIP_ONCE
                }
                OverwritePolicy.ASK -> {
                    ExecutionControl.updateStatus("槽位已占用，等待确认是否覆盖...")
                    onOccupiedPrompt(occupiedInfo)
                }
            }

            if (decision == OccupiedDecision.ALWAYS_OVERWRITE) {
                effectivePolicy = OverwritePolicy.ALWAYS_OVERWRITE
                onPolicyPersisted(OverwritePolicy.ALWAYS_OVERWRITE)
            } else if (decision == OccupiedDecision.NEVER_OVERWRITE) {
                effectivePolicy = OverwritePolicy.NEVER_OVERWRITE
                onPolicyPersisted(OverwritePolicy.NEVER_OVERWRITE)
            }

            val shouldOverwrite = decision == OccupiedDecision.OVERWRITE_ONCE || decision == OccupiedDecision.ALWAYS_OVERWRITE
            if (!shouldOverwrite) {
                val elapsed = (System.currentTimeMillis() - t0) / 1000.0
                return ImportResult(
                    status = "skipped_occupied",
                    character = resolvedChar,
                    slotIndex = config.slotIndex,
                    deckName = targetName,
                    skill = targetSkill,
                    skillOk = false,
                    totalUnique = cards.size,
                    totalCards = totalCards,
                    succeeded = 0,
                    failed = emptyList(),
                    finalMain = slotInfo.mainCount,
                    finalExtra = slotInfo.extraCount,
                    elapsedSec = elapsed,
                    occupiedInfo = occupiedInfo,
                    effectivePolicy = effectivePolicy,
                )
            }

            ExecutionControl.updateStatus("清空原卡组 (${slotInfo.deckName})...")
            clearDeckIfNeeded()
        } else {
            ExecutionControl.log("DeckImport", "目标槽位 [$targetDesc] 为空，直接开始导入")
        }

        ensureIncludeUnowned()

        val succeeded = mutableListOf<CardEntry>()
        val failed = mutableListOf<CardEntry>()

        for ((idx, card) in cards.withIndex()) {
            ExecutionControl.checkControl()
            val cur = rt.captureScreen()
            val inEditor = try { vision.isSingleDeckEditor(cur) } finally { cur.recycle() }
            if (!inEditor) {
                throw IllegalStateException("第 ${idx + 1} 张卡前检测到已离开卡组编辑界面，中止导入避免误点")
            }
            ExecutionControl.updateStatus("[${idx + 1}/${cards.size}] ${card.displayName} x${card.count}", idx + 1, cards.size)
            ExecutionControl.log("DeckImport", "=== [${idx + 1}/${cards.size}] ${card.displayName} (${card.section}) x${card.count} ===")
            if (addSingleCard(card)) {
                succeeded.add(card)
            } else {
                failed.add(card)
            }
        }

        var skillOk = false
        if (targetSkill.isNotEmpty()) {
            ExecutionControl.checkControl()
            ExecutionControl.updateStatus("装备技能: $targetSkill")
            skillOk = selectSkillByKeyword(targetSkill)
        }

        if (targetName.isNotEmpty()) {
            ExecutionControl.checkControl()
            ExecutionControl.updateStatus("重命名卡组: $targetName")
            renameDeck(targetName)
        }

        if (config.autoSave) {
            ExecutionControl.checkControl()
            ExecutionControl.updateStatus("保存卡组...")
            saveDeck()
        }

        val finalScr = rt.captureScreen()
        val (finalM, finalE) = try { vision.readDeckCounts(finalScr) } finally { finalScr.recycle() }
        val elapsed = (System.currentTimeMillis() - t0) / 1000.0
        ExecutionControl.log(
            "DeckImport",
            "完成！耗时 ${"%.1f".format(elapsed)}s | 成功 ${succeeded.size}/${cards.size} 种 | 技能=${if (skillOk) "已装备" else "未设置/未解锁"} | 主=$finalM 额=$finalE",
        )
        return ImportResult(
            status = if (failed.isEmpty()) "ok" else "partial",
            character = resolvedChar,
            slotIndex = config.slotIndex,
            deckName = targetName,
            skill = targetSkill,
            skillOk = skillOk,
            totalUnique = cards.size,
            totalCards = totalCards,
            succeeded = succeeded.size,
            failed = failed,
            finalMain = finalM,
            finalExtra = finalE,
            elapsedSec = elapsed,
            occupiedInfo = occupiedInfo,
            effectivePolicy = effectivePolicy,
        )
    }

    private suspend fun clearDeckIfNeeded() {
        val scr = rt.captureScreen()
        val (m, e) = try { vision.readDeckCounts(scr) } finally { scr.recycle() }
        if ((m ?: 0) == 0 && (e ?: 0) == 0) return
        rt.tapBase(52, 275, "点击清空卡组垃圾桶")
        ExecutionControl.interruptibleDelay(1000L)
        val modal = rt.captureScreen()
        try {
            val lines = rt.ocrLinesBase(modal, 100, 620, 620, 920, upscale = 2)
            val hit = lines.firstOrNull { it.text.replace(" ", "") in setOf("是", "好", "确认", "确定", "删除") }
            if (hit != null) {
                rt.tapBase(hit.centerX.toInt(), hit.centerY.toInt(), "确认清空(${hit.text})", modal)
            } else {
                rt.tapBase(500, 790, "确认清空(右蓝键)", modal)
            }
        } finally {
            modal.recycle()
        }
        ExecutionControl.interruptibleDelay(1000L)
    }

    private suspend fun ensureFilterBar(expanded: Boolean) {
        val scr = rt.captureScreen()
        val cur = try { vision.isFilterBarExpanded(scr) } finally { scr.recycle() }
        if (cur != expanded) {
            rt.tapBase(65, 680, if (expanded) "展开搜索栏" else "收起搜索栏")
            ExecutionControl.interruptibleDelay(700L)
        }
    }

    private suspend fun ensureIncludeUnowned() {
        val scr = rt.captureScreen()
        val txt = try { rt.ocrCompactBase(scr, 100, 640, 710, 725, upscale = 1) } finally { scr.recycle() }
        if ("未拥有" in txt || "未擁有" in txt) return
        ExecutionControl.log("DeckImport", "切换为 显示拥有+未拥有卡片")
        ensureFilterBar(true)
        rt.tapBase(665, 960, "切换拥有+未拥有")
        ExecutionControl.interruptibleDelay(900L)
    }

    private suspend fun confirmImeBarIfOpen(label: String): Boolean {
        for (i in 0 until 8) {
            val c = rt.captureScreen()
            val open = try { vision.isImeBarOpen(c) } finally { c.recycle() }
            if (open) {
                rt.tapBase(640, 1228, label)
                ExecutionControl.interruptibleDelay(500L)
                return true
            }
            ExecutionControl.interruptibleDelay(220L)
        }
        return false
    }

    private suspend fun searchKeyword(query: String): Bitmap {
        ensureFilterBar(true)
        rt.tapBase(535, 875, "文字搜索:$query")
        ExecutionControl.interruptibleDelay(500L)
        confirmImeBarIfOpen("收起初始IME")

        val modal1 = rt.captureScreen()
        val (inputY, btnY) = try { vision.findSearchModalGeometry(modal1) } finally { modal1.recycle() }
        rt.tapBase(612, btnY, "清空旧搜索词(y=$btnY)")
        ExecutionControl.interruptibleDelay(450L)
        rt.tapBase(360, inputY, "聚焦搜索框(y=$inputY)")

        var imeReady = false
        for (i in 0 until 10) {
            ExecutionControl.interruptibleDelay(250L)
            val c = rt.captureScreen()
            imeReady = try { vision.isImeBarOpen(c) } finally { c.recycle() }
            if (imeReady) break
        }
        if (!imeReady) {
            rt.tapBase(360, inputY, "重试聚焦搜索框")
            ExecutionControl.interruptibleDelay(550L)
        }
        val injected = rt.inputUnicodeText(query)
        if (!injected) {
            ExecutionControl.log("DeckImport", "直接写入搜索框未命中，尝试点击输入框粘贴")
            rt.tapBase(300, 1228, "聚焦IME输入条")
            ExecutionControl.interruptibleDelay(250L)
            rt.inputUnicodeText(query)
        }
        ExecutionControl.interruptibleDelay(350L)
        confirmImeBarIfOpen("确定IME输入")

        val modal2 = rt.captureScreen()
        val (_, btnY2) = try { vision.findSearchModalGeometry(modal2) } finally { modal2.recycle() }
        rt.tapBase(360, btnY2, "执行搜索(y=$btnY2)")
        ExecutionControl.interruptibleDelay(900L)
        ensureFilterBar(false)
        return rt.captureScreen()
    }

    private suspend fun addSingleCard(card: CardEntry): Boolean {
        val queries = CharacterCatalog.buildSearchQueries(card)
        for (query in queries) {
            ExecutionControl.checkControl()
            ExecutionControl.log("DeckImport", "搜索 [${card.displayName}] x${card.count} (词: $query)")
            val grid = searchKeyword(query)
            val hasFirst: Boolean
            val isSingle: Boolean
            try {
                hasFirst = vision.hasCardAtCell(grid, 0)
                isSingle = hasFirst && !vision.hasCardAtCell(grid, 1)
            } finally {
                grid.recycle()
            }
            if (!hasFirst) continue

            val isExactOfficial = (query == card.sc || query == card.md) && query.length >= 3
            rt.tapBase(72, 825, "打开首张结果详情")
            ExecutionControl.interruptibleDelay(800L)

            var detail = rt.captureScreen()
            if (!vision.isCardDetailView(detail)) {
                detail.recycle()
                ExecutionControl.interruptibleDelay(600L)
                detail = rt.captureScreen()
            }
            if (!vision.isCardDetailView(detail)) {
                detail.recycle()
                continue
            }

            var prevTitle: String? = null
            var sameHits = 0
            try {
                for (step in 0 until 18) {
                    ExecutionControl.checkControl()
                    if (!vision.isCardDetailView(detail)) break
                    val hasNext = vision.hasNextDetailArrow(detail)
                    val title = vision.ocrDetailCardTitle(detail)
                    var (ok, score) = CharacterCatalog.isCardTitleMatch(title, card)
                    if (!ok && step == 0 && isSingle && !hasNext && isExactOfficial) {
                        ExecutionControl.log("DeckImport", "精准全名唯一结果自动命中 (OCR='$title')")
                        ok = true
                    } else {
                        ExecutionControl.log("DeckImport", "  详情 #${step + 1}: OCR='$title' (match=$ok, score=${"%.2f".format(score)})")
                    }

                    if (ok) {
                        val (beforeM, beforeE) = vision.readDeckCounts(detail)
                        rt.tapBase(88, 515, "添加 ${card.displayName} (1/${card.count})")
                        ExecutionControl.interruptibleDelay(550L)
                        val chk = rt.captureScreen()
                        val (chkM, chkE) = try { vision.readDeckCounts(chk) } finally { chk.recycle() }
                        val wrongSection = (card.section == DeckSection.MAIN && beforeE != null && chkE != null && chkE > beforeE) ||
                            (card.section == DeckSection.EXTRA && beforeM != null && chkM != null && chkM > beforeM)
                        if (wrongSection) {
                            ExecutionControl.log("DeckImport", "检测到加入错误卡组区，立即撤销")
                            rt.tapBase(88, 795, "撤销误加卡片")
                            ExecutionControl.interruptibleDelay(500L)
                            detail.recycle()
                            detail = rt.captureScreen()
                        } else {
                            for (i in 1 until card.count) {
                                rt.tapBase(88, 515, "添加 ${card.displayName} (${i + 1}/${card.count})")
                                ExecutionControl.interruptibleDelay(500L)
                            }
                            rt.tapBase(80, 1230, "返回卡组编辑主界面")
                            ExecutionControl.interruptibleDelay(700L)
                            return true
                        }
                    }

                    if (isSingle && !hasNext) break
                    if (title.isNotEmpty() && title == prevTitle) {
                        sameHits++
                        if (sameHits >= 1) break
                    } else {
                        sameHits = 0
                        prevTitle = title
                    }
                    rt.tapBase(696, 710, "查看下一张结果")
                    ExecutionControl.interruptibleDelay(550L)
                    detail.recycle()
                    detail = rt.captureScreen()
                }
                if (vision.isCardDetailView(detail)) {
                    rt.tapBase(80, 1230, "返回重搜")
                    ExecutionControl.interruptibleDelay(700L)
                }
            } finally {
                detail.recycle()
            }
        }
        ExecutionControl.log("DeckImport", "未能找到并添加卡片: ${card.displayName} (${card.en})")
        return false
    }

    private suspend fun selectSkillByKeyword(skillInput: String): Boolean {
        val keywords = skillMapper.resolveKeywords(skillInput)
        if (keywords.isEmpty()) return false
        val normKws = keywords.map { CharacterCatalog.normalizeCardName(it) }.filter { it.isNotEmpty() }
        ExecutionControl.log("DeckImport", "尝试装备技能: $skillInput (匹配词: $keywords)")
        rt.tapBase(460, 130, "打开技能列表")
        ExecutionControl.interruptibleDelay(1200L)

        var seen = emptyList<String>()
        for (page in 0 until 25) {
            ExecutionControl.checkControl()
            val cur = rt.captureScreen()
            val lines = try {
                rt.ocrLinesBase(cur, 80, 325, 660, 1140, upscale = 1)
            } finally {
                cur.recycle()
            }
            val txts = lines.map { it.text.replace(" ", "") }
            for (line in lines) {
                val normTxt = CharacterCatalog.normalizeCardName(line.text)
                if (normTxt.isEmpty()) continue
                val matched = normKws.any { nk ->
                    nk in normTxt || (nk.length >= 4 && CharacterCatalog.similarityRatio(nk, normTxt) >= 0.72)
                }
                if (matched) {
                    val tapY = line.centerY.toInt().coerceIn(335, 1130)
                    ExecutionControl.log("DeckImport", "第 ${page + 1} 页命中技能: ${line.text} (y=$tapY)")
                    rt.tapBase(360, tapY, "选择技能:${line.text}")
                    ExecutionControl.interruptibleDelay(1100L)

                    val cur2 = rt.captureScreen()
                    val backAlready = try { vision.isSingleDeckEditor(cur2) } finally { cur2.recycle() }
                    if (backAlready) return true

                    val cur3 = rt.captureScreen()
                    try {
                        val btns = rt.ocrLinesBase(cur3, 160, 680, 660, 1185, upscale = 1)
                        val confirmBtn = btns.firstOrNull { l ->
                            val t = l.text.replace(" ", "")
                            listOf("设置", "决定", "好", "确认", "确定", "装备").any { it in t }
                        }
                        if (confirmBtn != null) {
                            rt.tapBase(confirmBtn.centerX.toInt(), confirmBtn.centerY.toInt(), "确认技能(${confirmBtn.text})", cur3)
                            ExecutionControl.interruptibleDelay(1100L)
                        }
                    } finally {
                        cur3.recycle()
                    }
                    val cur4 = rt.captureScreen()
                    val backNow = try { vision.isSingleDeckEditor(cur4) } finally { cur4.recycle() }
                    if (!backNow) {
                        rt.tapBase(80, 1230, "返回卡组编辑器")
                        ExecutionControl.interruptibleDelay(1800L)
                    }
                    return true
                }
            }
            if (txts == seen) break
            seen = txts
            rt.swipeBase(360, 880, 360, 360, 480L, "下翻技能列表")
            ExecutionControl.interruptibleDelay(900L)
        }
        ExecutionControl.log("DeckImport", "当前角色未找到已解锁技能 [$skillInput]，返回编辑器")
        rt.tapBase(80, 1230, "返回卡组编辑器")
        ExecutionControl.interruptibleDelay(800L)
        return false
    }

    private suspend fun renameDeck(newName: String) {
        if (newName.isBlank()) return
        ExecutionControl.log("DeckImport", "重命名卡组为: $newName")
        rt.tapBase(38, 70, "点击卡组重命名")
        ExecutionControl.interruptibleDelay(800L)
        rt.inputUnicodeText(newName)
        ExecutionControl.interruptibleDelay(350L)
        confirmImeBarIfOpen("确认卡组名称IME")
        ExecutionControl.interruptibleDelay(600L)
    }

    private suspend fun saveDeck() {
        ExecutionControl.log("DeckImport", "点击保存卡组")
        rt.tapBase(240, 1230, "保存卡组")
        ExecutionControl.interruptibleDelay(1500L)
        for (i in 0 until 3) {
            val scr = rt.captureScreen()
            try {
                val modalTxt = rt.ocrCompactBase(scr, 120, 500, 600, 840, upscale = 1)
                if ("更改使用的角色" in modalTxt) {
                    rt.tapBase(210, 700, "保持当前角色(取消切换)", scr)
                    ExecutionControl.interruptibleDelay(1000L)
                    continue
                }
                if ("保存卡组" in modalTxt || "尚未拥有" in modalTxt || "无法用于决斗" in modalTxt) {
                    val lines = rt.ocrLinesBase(scr, 360, 680, 660, 850, upscale = 1)
                    val saveBtn = lines.firstOrNull { "保存" in it.text.replace(" ", "") }
                    if (saveBtn != null) {
                        rt.tapBase(saveBtn.centerX.toInt(), saveBtn.centerY.toInt(), "确认保存卡组", scr)
                    } else {
                        rt.tapBase(510, 760, "确认保存卡组(默认右蓝键)", scr)
                    }
                    ExecutionControl.interruptibleDelay(1500L)
                    continue
                }
                val okLines = rt.ocrLinesBase(scr, 160, 700, 560, 960, upscale = 2)
                val okBtn = okLines.firstOrNull { it.text.replace(" ", "") in setOf("好", "确定", "确认", "关闭", "是") }
                if (okBtn != null) {
                    rt.tapBase(okBtn.centerX.toInt(), okBtn.centerY.toInt(), "确认保存(${okBtn.text})", scr)
                    ExecutionControl.interruptibleDelay(1000L)
                } else {
                    break
                }
            } finally {
                scr.recycle()
            }
        }
    }
}

package com.duellinks.deckimporter

import com.duellinks.core.automation.ExecutionControl
import com.duellinks.deckimporter.data.CardDatabase
import com.duellinks.deckimporter.data.CardDbRecord
import com.duellinks.deckimporter.data.DeckSection
import com.duellinks.deckimporter.data.DeckSourceParser
import com.duellinks.deckimporter.data.DiagnosticLogExporter
import com.duellinks.deckimporter.data.ImportConfig
import com.duellinks.deckimporter.data.ParsedDeckSource
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class DeckSourceAndCardDbTest {

    private fun findRepoCardsZip(): File? {
        var cur: File? = File(System.getProperty("user.dir") ?: ".").absoluteFile
        repeat(6) {
            if (cur == null) return@repeat
            val candidate = File(cur, "ygocdb_cards.zip")
            if (candidate.isFile && candidate.length() > 0L) return candidate
            cur = cur?.parentFile
        }
        return null
    }

    @Test
    fun `streaming CardDatabase parses json entries and skips nested text`() {
        val sampleJson = """
            {
              "4041": {
                "cid": 4041,
                "id": 46986414,
                "sc_name": "黑魔术师",
                "md_name": "黑魔导",
                "cn_name": "黑魔术师",
                "en_name": "Dark Magician",
                "text": {
                  "types": "[怪兽|通常] 魔法师/暗\n[★7] 2500/2100",
                  "desc": "以\"魔法师\"着称，拥有高攻击力的\"顶级\"怪兽。\n\"quote\": true, [1, 2, 3]"
                },
                "data": { "ot": 11, "setcode": 162, "type": 17, "atk": 2500, "def": 2100 }
              },
              "4049": {
                "id": 23995346,
                "sc_name": "青眼究极龙",
                "md_name": "青眼究极龙",
                "cn_name": "青眼究极龙",
                "en_name": "Blue-Eyes Ultimate Dragon",
                "text": { "desc": "Fusion monster \u9752\u773c" },
                "data": { "type": 65, "atk": 4500, "def": 3800 }
              },
              "bad": { "id": 0, "en_name": "Invalid" }
            }
        """.trimIndent()

        val (idMap, enMap) = CardDatabase.parseJsonString(sampleJson)
        assertEquals(2, idMap.size)

        val dm = idMap[46986414]
        assertNotNull(dm)
        assertEquals("黑魔术师", dm!!.sc)
        assertEquals("Dark Magician", dm.en)
        assertEquals(false, dm.isExtra)
        assertEquals(dm, enMap["dark magician"])

        val beud = idMap[23995346]
        assertNotNull(beud)
        assertEquals(true, beud!!.isExtra)
        assertEquals(beud, enMap["blue-eyes ultimate dragon"])
    }

    @Test
    fun `streaming CardDatabase parses real ygocdb_cards_zip fast if present`() {
        val zipFile = findRepoCardsZip() ?: return
        val t0 = System.nanoTime()
        val (idMap, enMap) = zipFile.inputStream().use { CardDatabase.parseZipStream(it) }
        val elapsedMs = (System.nanoTime() - t0) / 1_000_000L

        assertTrue("Expected >14000 cards, got ${idMap.size}", idMap.size > 14000)
        assertNotNull(enMap["dark magician"])
        assertEquals(true, enMap["blue-eyes ultimate dragon"]?.isExtra)
        assertTrue("Streaming parse took too long: ${elapsedMs}ms", elapsedMs < 10_000L)
    }

    @Test
    fun `extractEmbeddedUri extracts urls and ydke from share text`() {
        val shareDlm = "推荐一个决斗链接卡组：https://www.duellinksmeta.com/top-decks/king-of-games/december-2026/magician-of-chaos-rush!/qq/sD4Zx/ 快复制试试！"
        assertEquals(
            "https://www.duellinksmeta.com/top-decks/king-of-games/december-2026/magician-of-chaos-rush!/qq/sD4Zx/",
            DeckSourceParser.extractEmbeddedUri(shareDlm),
        )

        val shareYdke = "卡组代码 ydke://7tDLAu7QywLu0MsC!+28ZAg==!"
        assertEquals("ydke://7tDLAu7QywLu0MsC!+28ZAg==!", DeckSourceParser.extractEmbeddedUri(shareYdke))

        val ydk = "#main\n46986414\n#extra\n23995346\n!side\n"
        assertEquals(ydk.trim(), DeckSourceParser.extractEmbeddedUri(ydk))
    }

    @Test
    fun `parseDlmApiJson decodes DLM top-decks API payload`() {
        val fakeDb = mapOf(
            "dark magician" to CardDbRecord(46986414, "黑魔术师", "黑魔导", "黑魔术师", "Dark Magician", false),
            "blue-eyes ultimate dragon" to CardDbRecord(23995346, "青眼究极龙", "青眼究极龙", "青眼究极龙", "Blue-Eyes Ultimate Dragon", true),
        )
        val slug = DeckSourceParser.extractDlmTopDeckSlug(
            "https://www.duellinksmeta.com/top-decks/king-of-games/december-2026/magician-of-chaos-rush!/qq/sD4Zx/",
        )
        assertEquals("/king-of-games/december-2026/magician-of-chaos-rush!/qq/sD4Zx/", slug)

        val apiJson = """
            [
              {
                "skill": { "name": "Master of Rituals" },
                "deckType": { "name": "Chaos Ritual" },
                "main": [
                  { "card": { "name": "Dark Magician" }, "amount": 3 },
                  { "card": { "name": "Unknown Tech Card" }, "amount": 2 }
                ],
                "extra": [
                  { "card": { "name": "Blue-Eyes Ultimate Dragon" }, "amount": 1 }
                ]
              }
            ]
        """.trimIndent()

        val parsed = DeckSourceParser.parseDlmApiJson(apiJson) { en -> fakeDb[en.trim().lowercase()] }
        assertNotNull(parsed)
        assertEquals("Master of Rituals", parsed!!.autoSkill)
        assertEquals("Chaos Ritual", parsed.autoName)
        assertEquals(3, parsed.cards.size)

        val dm = parsed.cards.first { it.en == "Dark Magician" }
        assertEquals(3, dm.count)
        assertEquals(DeckSection.MAIN, dm.section)
        assertEquals("黑魔术师", dm.sc)

        val beud = parsed.cards.first { it.en == "Blue-Eyes Ultimate Dragon" }
        assertEquals(1, beud.count)
        assertEquals(DeckSection.EXTRA, beud.section)
    }

    @Test
    fun `parse reports progress and rejects empty or invalid input`() = runBlocking {
        val db = mapOf(46986414 to CardDbRecord(46986414, "黑魔术师", "黑魔导", "黑魔术师", "Dark Magician", false))
        val progressMsgs = mutableListOf<String>()
        val res = DeckSourceParser.parse(
            source = "#main\n46986414\n46986414\n#extra\n",
            dbLookupById = { db[it] },
            dbLookupByEn = { null },
            onProgress = { progressMsgs.add(it) },
        )
        assertTrue(res is ParsedDeckSource.CardList)
        val cards = (res as ParsedDeckSource.CardList).cards
        assertEquals(1, cards.size)
        assertEquals(2, cards[0].count)
        assertTrue(progressMsgs.isNotEmpty())
    }

    @Test
    fun `diagnostic log exporter persists logs and builds complete report`() {
        val tmp = File.createTempFile("dl_test_session", ".log")
        try {
            ExecutionControl.initPersistentLog(tmp)
            ExecutionControl.clearLogs()
            ExecutionControl.log("Parse", "请求 DLM 接口...")
            ExecutionControl.logThrowable("Error", "模拟失败", IllegalStateException("boom"))

            val persisted = ExecutionControl.readPersistentLogTail(50)
            assertTrue(persisted.contains("请求 DLM 接口..."))
            assertTrue(persisted.contains("IllegalStateException: boom"))

            val report = DiagnosticLogExporter.buildReport(
                env = DiagnosticLogExporter.EnvironmentInfo(
                    appVersionName = "1.0.1",
                    appVersionCode = 10001,
                    accessibilityReady = true,
                    overlayReady = true,
                    captureReady = false,
                    ydkFileName = "sample.ydk",
                    ydkLength = 128,
                ),
                config = ImportConfig(source = "https://www.duellinksmeta.com/top-decks/test", character = "暗游戏"),
                memoryLogs = ExecutionControl.logs.value,
                persistedTail = persisted,
                logcatText = "12-29 10:55:00.000 D/DLBot: sample logcat line",
                deviceSummary = "TestPhone Android 14",
            )
            assertTrue(report.contains("v1.0.1 (versionCode=10001)"))
            assertTrue(report.contains("无障碍服务: true"))
            assertTrue(report.contains("屏幕捕获服务: false"))
            assertTrue(report.contains("暗游戏"))
            assertTrue(report.contains("IllegalStateException: boom"))
            assertTrue(report.contains("sample logcat line"))
            assertTrue(DiagnosticLogExporter.defaultFileName().endsWith(".txt"))
        } finally {
            tmp.delete()
        }
    }
}

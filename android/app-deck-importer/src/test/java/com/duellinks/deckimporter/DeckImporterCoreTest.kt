package com.duellinks.deckimporter

import com.duellinks.deckimporter.data.CardDbRecord
import com.duellinks.deckimporter.data.DeckSection
import com.duellinks.deckimporter.data.DeckSourceParser
import com.duellinks.deckimporter.data.ParsedDeckSource
import com.duellinks.deckimporter.engine.CharacterCatalog
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.Base64

class DeckImporterCoreTest {

    @Test
    fun characterBioDisambiguationZeroFalsePositives() {
        val bioYamiYugi = "在武藤游戏完成千年积木后，寄宿于其体内的王之魂为了取回与自身过去有关的记忆而参与无数的对决。这套服装是“搭档”武藤游戏准备穿去和真崎杏子约会"
        val bioYugiMuto = "完成千年积木后，武藤游戏将王之灵魂吸收进了体内。这身穿着是他为“另一个我”暗游戏和真崎杏子的约会所准备的。"
        val bioBakura = "当游戏的同学貘良的身体被寄身于千年智慧轮中的邪灵所占据，他就化身成为了暗貘良。冷酷无情的他会为达到目的不择手段。"
        val bioKaiba = "游戏的宿敌、世界一流游戏企业“海马集团”的总裁。极度骄傲和自信的海马一心成为史上最伟大的决斗者。"
        val bioCrow = "乌鸦、游星和杰克三人自小就是好朋友。乌鸦的粗鲁外表下隐藏着一颗善良的心。他的王牌怪兽是龙印者的龙“黑翼龙”。"
        val bioYusei = "拥有赤龙之印记的龙印者之一。身穿为WRGP准备的骑乘服、以5D's队成员身份奋战到底的游星领悟了超越速度的境界“加速同步”。"

        fun hit(name: String, bio: String): Boolean {
            val prof = CharacterCatalog.resolveProfile(name)
            return CharacterCatalog.matchesCharacterText("未知角色", bio, name, prof).first
        }

        assertTrue(hit("暗游戏", bioYamiYugi))
        assertFalse(hit("暗游戏", bioYugiMuto))
        assertFalse(hit("暗游戏", bioBakura))
        assertTrue(hit("武藤游戏", bioYugiMuto))
        assertFalse(hit("武藤游戏", bioYamiYugi))
        assertTrue(hit("海马濑人", bioKaiba))
        assertFalse(hit("真崎杏子", bioYamiYugi))
        assertTrue(hit("乌鸦", bioCrow))
        assertFalse(hit("不动游星", bioCrow))
        assertTrue(hit("不动游星", bioYusei))
        assertTrue(hit("暗貘良", bioBakura))
    }

    @Test
    fun ydkeAndYdkAndOfficialLinkParsing() {
        assertTrue(DeckSourceParser.isKonamiOfficialLink("https://duellinks.konami.net/att/0123456789abcdef"))
        assertFalse(DeckSourceParser.isKonamiOfficialLink("https://www.duellinksmeta.com/top-decks/foo"))

        val mainBytes = ByteBuffer.allocate(8).order(ByteOrder.LITTLE_ENDIAN).putInt(89631139).putInt(89631139).array()
        val extraBytes = ByteBuffer.allocate(4).order(ByteOrder.LITTLE_ENDIAN).putInt(23995346).array()
        val ydke = "ydke://${Base64.getEncoder().encodeToString(mainBytes)}!${Base64.getEncoder().encodeToString(extraBytes)}!!"
        val (m, e) = DeckSourceParser.decodeYdke(ydke)
        assertEquals(listOf(89631139, 89631139), m)
        assertEquals(listOf(23995346), e)

        val ydk = """
            #created by test
            #main
            89631139
            89631139
            #extra
            23995346
            !side
            46986414
        """.trimIndent()
        val (ym, ye) = DeckSourceParser.parseYdkText(ydk)
        assertEquals(listOf(89631139, 89631139), ym)
        assertEquals(listOf(23995346), ye)
    }

    @Test
    fun dlmHtmlParserExtractsCardsSkillAndName() {
        val html = """
            <html><head><title>Snake-Eye Deck from Player | Duel Links Meta</title></head>
            <body>
              <a href="/skills/Eyes%20of%20Sovereign%20Defiance">skill</a>
              <a href="/cards/Snake-Eye%20Ash" class="image-wrapper">c1</a>
              <a href="/cards/Snake-Eye%20Ash" class="image-wrapper">c2</a>
              <a href="/cards/Linkuriboh" class="image-wrapper">c3</a>
            </body></html>
        """.trimIndent()

        val fakeDb = mapOf(
            "snake-eye ash" to CardDbRecord(1, "蛇眼梣树", "", "", "Snake-Eye Ash", false),
            "linkuriboh" to CardDbRecord(2, "连接栗子球", "", "", "Linkuriboh", true),
        )
        val parsed = DeckSourceParser.parseDlmHtml(html) { fakeDb[it.lowercase()] }
        assertTrue(parsed is ParsedDeckSource.CardList)
        assertEquals("Eyes of Sovereign Defiance", parsed.autoSkill)
        assertEquals("Snake-Eye", parsed.autoName)
        assertEquals(2, parsed.cards.size)
        assertEquals(DeckSection.MAIN, parsed.cards[0].section)
        assertEquals(2, parsed.cards[0].count)
        assertEquals(DeckSection.EXTRA, parsed.cards[1].section)
        assertEquals(1, parsed.cards[1].count)
    }
}

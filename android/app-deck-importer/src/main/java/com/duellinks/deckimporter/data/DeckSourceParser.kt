package com.duellinks.deckimporter.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLDecoder
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.Base64

/**
 * Pure-Kotlin standalone deck source parser (zero browser / zero AI needed).
 * Supports:
 * 1. Konami official share link (`https://duellinks.konami.net/att/...` or `duellinks://...`)
 * 2. Duel Links Meta deck URL (`https://www.duellinksmeta.com/...`)
 * 3. `ydke://...` URI (or raw `main!extra!side` Base64 payload)
 * 4. `.ydk` plain text content (`#main` / `#extra` card IDs)
 */
object DeckSourceParser {

    private val SKILL_HREF_REGEX = Regex("""href="/skills/([^"]+)"""")
    private val TITLE_REGEX = Regex("""<title>(.*?)</title>""", setOf(RegexOption.DOT_MATCHES_ALL, RegexOption.IGNORE_CASE))
    private val CARD_HREF_REGEX = Regex("""<a\s+href="/cards/([^"]+)"\s+class="image-wrapper""")
    private val DECK_TITLE_SUFFIX = Regex("""\s+Deck\s+from\s+.*$""", RegexOption.IGNORE_CASE)

    fun isKonamiOfficialLink(raw: String): Boolean {
        val low = raw.trim().lowercase()
        return low.startsWith("https://duellinks.konami.net/att/") ||
            low.startsWith("http://duellinks.konami.net/att/") ||
            low.startsWith("duellinks://")
    }

    suspend fun parse(
        source: String,
        dbLookupById: (Int) -> CardDbRecord?,
        dbLookupByEn: (String) -> CardDbRecord?,
        ydkFileText: String? = null,
    ): ParsedDeckSource = withContext(Dispatchers.IO) {
        val src = source.trim()
        if (!ydkFileText.isNullOrBlank()) {
            val (mainIds, extraIds) = parseYdkText(ydkFileText)
            return@withContext ParsedDeckSource.CardList(
                cards = idsToEntries(mainIds, extraIds, dbLookupById),
                autoSkill = "",
                autoName = "",
            )
        }
        if (src.isEmpty()) {
            throw IllegalArgumentException("请输入卡组来源（DLM 网址、ydke:// 代码、Konami 官方链接或选择 .ydk 文件）")
        }
        if (isKonamiOfficialLink(src)) {
            return@withContext ParsedDeckSource.KonamiOfficialLink(src)
        }
        val low = src.lowercase()
        if (low.startsWith("http://") || low.startsWith("https://")) {
            val html = fetchUrlText(src)
            return@withContext parseDlmHtml(html, dbLookupByEn)
        }
        if (low.startsWith("ydke://") || ("!" in src && src.length >= 16 && !src.contains("\n"))) {
            val (mainIds, extraIds) = decodeYdke(src)
            return@withContext ParsedDeckSource.CardList(
                cards = idsToEntries(mainIds, extraIds, dbLookupById),
                autoSkill = "",
                autoName = "",
            )
        }
        if ("#main" in src || "#extra" in src) {
            val (mainIds, extraIds) = parseYdkText(src)
            return@withContext ParsedDeckSource.CardList(
                cards = idsToEntries(mainIds, extraIds, dbLookupById),
                autoSkill = "",
                autoName = "",
            )
        }
        throw IllegalArgumentException("无法识别的卡组来源格式：$src")
    }

    fun decodeYdke(ydke: String): Pair<List<Int>, List<Int>> {
        val trimmed = ydke.trim().removePrefix("ydke://").removePrefix("YDKE://")
        val parts = trimmed.split("!")
        fun decodePart(b64: String): List<Int> {
            if (b64.isEmpty()) return emptyList()
            val bytes = Base64.getDecoder().decode(b64)
            val count = bytes.size / 4
            val buf = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
            return List(count) { buf.int }
        }
        val main = if (parts.isNotEmpty()) decodePart(parts[0]) else emptyList()
        val extra = if (parts.size > 1) decodePart(parts[1]) else emptyList()
        return main to extra
    }

    fun parseYdkText(content: String): Pair<List<Int>, List<Int>> {
        val main = mutableListOf<Int>()
        val extra = mutableListOf<Int>()
        var section = ""
        for (rawLine in content.lineSequence()) {
            val line = rawLine.trim()
            if (line.isEmpty()) continue
            when {
                line == "#main" -> section = "main"
                line == "#extra" -> section = "extra"
                line.startsWith("!side") -> section = "side"
                line.all { it.isDigit() } -> {
                    val id = line.toIntOrNull() ?: continue
                    if (section == "main") main.add(id) else if (section == "extra") extra.add(id)
                }
            }
        }
        return main to extra
    }

    fun parseDlmHtml(
        html: String,
        dbLookupByEn: (String) -> CardDbRecord?,
    ): ParsedDeckSource.CardList {
        val skillRaw = SKILL_HREF_REGEX.find(html)?.groupValues?.getOrNull(1)
        val skillEn = skillRaw?.let { decodeHtmlAndUrl(it) } ?: ""

        val titleRaw = TITLE_REGEX.find(html)?.groupValues?.getOrNull(1)
        val suggestedName = if (titleRaw != null) {
            val base = unescapeHtmlEntities(titleRaw).substringBefore("|").trim()
            DECK_TITLE_SUFFIX.replace(base, "").trim().take(16)
        } else {
            ""
        }

        val enNames = CARD_HREF_REGEX.findAll(html).map { decodeHtmlAndUrl(it.groupValues[1]) }.toList()
        if (enNames.isEmpty()) {
            throw IllegalStateException("未能从 DLM 页面解析到卡表，请确认网址为有效的 Duel Links Meta 卡组页面")
        }

        val counts = LinkedHashMap<String, Int>()
        for (name in enNames) {
            counts[name] = (counts[name] ?: 0) + 1
        }

        val entries = counts.map { (en, cnt) ->
            val rec = dbLookupByEn(en)
            if (rec != null) {
                CardEntry(
                    id = rec.id,
                    sc = rec.sc,
                    md = rec.md,
                    cn = rec.cn,
                    en = rec.en,
                    section = if (rec.isExtra) DeckSection.EXTRA else DeckSection.MAIN,
                    count = cnt,
                )
            } else {
                CardEntry(
                    id = 0,
                    sc = en,
                    md = "",
                    cn = "",
                    en = en,
                    section = DeckSection.MAIN,
                    count = cnt,
                )
            }
        }.sortedBy { if (it.section == DeckSection.MAIN) 0 else 1 }

        return ParsedDeckSource.CardList(cards = entries, autoSkill = skillEn, autoName = suggestedName)
    }

    private fun idsToEntries(
        mainIds: List<Int>,
        extraIds: List<Int>,
        dbLookupById: (Int) -> CardDbRecord?,
    ): List<CardEntry> {
        val out = mutableListOf<CardEntry>()
        for ((section, ids) in listOf(DeckSection.MAIN to mainIds, DeckSection.EXTRA to extraIds)) {
            val counts = LinkedHashMap<Int, Int>()
            for (cid in ids) counts[cid] = (counts[cid] ?: 0) + 1
            for ((cid, cnt) in counts) {
                val rec = dbLookupById(cid)
                out.add(
                    CardEntry(
                        id = cid,
                        sc = rec?.sc ?: "",
                        md = rec?.md ?: "",
                        cn = rec?.cn ?: "",
                        en = rec?.en ?: "",
                        section = section,
                        count = cnt,
                    )
                )
            }
        }
        return out
    }

    private fun fetchUrlText(urlStr: String): String {
        val conn = (URL(urlStr).openConnection() as HttpURLConnection).apply {
            instanceFollowRedirects = true
            connectTimeout = 20_000
            readTimeout = 20_000
            setRequestProperty("User-Agent", "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36")
        }
        try {
            val code = conn.responseCode
            if (code !in 200..299) {
                throw IllegalStateException("访问网页失败 (HTTP $code)")
            }
            return conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
        } finally {
            conn.disconnect()
        }
    }

    internal fun decodeHtmlAndUrl(raw: String): String {
        val unescaped = unescapeHtmlEntities(raw)
        return try {
            URLDecoder.decode(unescaped.replace("+", "%2B"), "UTF-8")
        } catch (_: Exception) {
            unescaped
        }
    }

    internal fun unescapeHtmlEntities(input: String): String {
        return input
            .replace("&amp;", "&")
            .replace("&quot;", "\"")
            .replace("&#39;", "'")
            .replace("&#x27;", "'")
            .replace("&apos;", "'")
            .replace("&lt;", "<")
            .replace("&gt;", ">")
    }
}

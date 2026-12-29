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
    private val CARD_HREF_FLEX_REGEX = Regex("""<a\s+[^>]*class="[^"]*image-wrapper[^"]*"[^>]*href="/cards/([^"]+)"""")
    private val EMBEDDED_URI_REGEX = Regex("""((?:https?://|ydke://|duellinks://)[^\s<>"'\)]+)""", RegexOption.IGNORE_CASE)
    private val DECK_TITLE_SUFFIX = Regex("""\s+Deck\s+from\s+.*$""", RegexOption.IGNORE_CASE)

    fun isKonamiOfficialLink(raw: String): Boolean {
        val low = raw.trim().lowercase()
        return low.startsWith("https://duellinks.konami.net/att/") ||
            low.startsWith("http://duellinks.konami.net/att/") ||
            low.startsWith("duellinks://")
    }

    internal fun extractEmbeddedUri(raw: String): String {
        val trimmed = raw.trim()
        if (trimmed.isEmpty() || "#main" in trimmed || "#extra" in trimmed) {
            return trimmed
        }
        val low = trimmed.lowercase()
        if (low.startsWith("http://") || low.startsWith("https://") ||
            low.startsWith("ydke://") || low.startsWith("duellinks://")
        ) {
            return trimmed
        }
        return EMBEDDED_URI_REGEX.find(trimmed)?.groupValues?.getOrNull(1)
            ?.trimEnd('.', ',', ';', '。', '，', '；', '】', ']')
            ?: trimmed
    }

    suspend fun parse(
        source: String,
        dbLookupById: (Int) -> CardDbRecord?,
        dbLookupByEn: (String) -> CardDbRecord?,
        ydkFileText: String? = null,
        onProgress: (String) -> Unit = {},
    ): ParsedDeckSource = withContext(Dispatchers.IO) {
        val src = source.trim()
        if (!ydkFileText.isNullOrBlank()) {
            onProgress("解析来源: 解析 YDK 文件...")
            val (mainIds, extraIds) = parseYdkText(ydkFileText)
            onProgress("解析来源: 加载离线卡库 (${mainIds.size + extraIds.size} 张)...")
            val cards = idsToEntries(mainIds, extraIds, dbLookupById)
            onProgress("解析来源: 已匹配 ${cards.size} 种卡")
            return@withContext ParsedDeckSource.CardList(
                cards = cards,
                autoSkill = "",
                autoName = "",
            )
        }
        if (src.isEmpty()) {
            throw IllegalArgumentException("请输入卡组来源（DLM 网址、ydke:// 代码、Konami 官方链接或选择 .ydk 文件）")
        }
        val normalizedSrc = extractEmbeddedUri(src)
        if (isKonamiOfficialLink(normalizedSrc)) {
            return@withContext ParsedDeckSource.KonamiOfficialLink(normalizedSrc)
        }
        val low = normalizedSrc.lowercase()
        if (low.startsWith("http://") || low.startsWith("https://")) {
            return@withContext parseDlmUrl(normalizedSrc, dbLookupByEn, onProgress)
        }
        if (low.startsWith("ydke://") || ("!" in normalizedSrc && normalizedSrc.length >= 16 && !normalizedSrc.contains("\n"))) {
            onProgress("解析来源: 解码 YDKE...")
            val (mainIds, extraIds) = decodeYdke(normalizedSrc)
            onProgress("解析来源: 加载离线卡库 (${mainIds.size + extraIds.size} 张)...")
            val cards = idsToEntries(mainIds, extraIds, dbLookupById)
            onProgress("解析来源: 已匹配 ${cards.size} 种卡")
            return@withContext ParsedDeckSource.CardList(
                cards = cards,
                autoSkill = "",
                autoName = "",
            )
        }
        if ("#main" in src || "#extra" in src) {
            onProgress("解析来源: 解析 YDK 文本...")
            val (mainIds, extraIds) = parseYdkText(src)
            onProgress("解析来源: 加载离线卡库 (${mainIds.size + extraIds.size} 张)...")
            val cards = idsToEntries(mainIds, extraIds, dbLookupById)
            onProgress("解析来源: 已匹配 ${cards.size} 种卡")
            return@withContext ParsedDeckSource.CardList(
                cards = cards,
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

    private suspend fun parseDlmUrl(
        urlStr: String,
        dbLookupByEn: (String) -> CardDbRecord?,
        onProgress: (String) -> Unit,
    ): ParsedDeckSource.CardList {
        val dlmSlug = extractDlmTopDeckSlug(urlStr)
        if (dlmSlug != null) {
            onProgress("解析来源: 请求 DLM 接口...")
            val apiResult = runCatchingApiOrNull(dlmSlug, dbLookupByEn, onProgress)
            if (apiResult != null && apiResult.cards.isNotEmpty()) {
                return apiResult
            }
        }

        onProgress("解析来源: 下载卡组网页...")
        val html = fetchUrlText(urlStr, timeoutMs = 15_000L)
        onProgress("解析来源: 提取卡名与匹配卡库...")
        val parsed = try {
            parseDlmHtml(html, dbLookupByEn)
        } catch (e: IllegalStateException) {
            val flexParsed = parseDlmHtmlFlex(html, dbLookupByEn)
            if (flexParsed != null) {
                flexParsed
            } else if (isChallengeHtml(html)) {
                throw IllegalStateException("网页受 Cloudflare 或动态脚本保护，请改用 ydke://、.ydk 或 Konami 官方链接")
            } else {
                throw e
            }
        }
        onProgress("解析来源: 已匹配 ${parsed.cards.size} 种卡")
        return parsed
    }

    private suspend fun runCatchingApiOrNull(
        dlmSlug: String,
        dbLookupByEn: (String) -> CardDbRecord?,
        onProgress: (String) -> Unit,
    ): ParsedDeckSource.CardList? {
        val candidates = linkedSetOf(dlmSlug)
        if (dlmSlug.endsWith("/")) {
            candidates.add(dlmSlug.trimEnd('/'))
        } else {
            candidates.add("$dlmSlug/")
        }
        for (candidate in candidates) {
            val apiUrl = "https://www.duellinksmeta.com/api/v1/top-decks?url=" +
                java.net.URLEncoder.encode(candidate, "UTF-8")
            val jsonText = try {
                fetchUrlText(apiUrl, timeoutMs = 10_000L)
            } catch (ce: kotlinx.coroutines.CancellationException) {
                throw ce
            } catch (_: Exception) {
                continue
            }
            onProgress("解析来源: 加载离线卡库...")
            val parsed = try {
                parseDlmApiJson(jsonText, dbLookupByEn)
            } catch (_: Exception) {
                null
            }
            if (parsed != null && parsed.cards.isNotEmpty()) {
                onProgress("解析来源: 已匹配 ${parsed.cards.size} 种卡")
                return parsed
            }
        }
        return null
    }

    internal fun extractDlmTopDeckSlug(urlStr: String): String? {
        return try {
            val uri = java.net.URI(urlStr.trim())
            val host = uri.host?.lowercase() ?: return null
            if (!host.endsWith("duellinksmeta.com")) return null
            val path = uri.path ?: return null
            if (!path.startsWith("/top-decks/")) return null
            val slug = path.removePrefix("/top-decks")
            if (slug.length <= 1) null else slug
        } catch (_: Exception) {
            null
        }
    }

    internal fun parseDlmApiJson(
        jsonText: String,
        dbLookupByEn: (String) -> CardDbRecord?,
    ): ParsedDeckSource.CardList? {
        val trimmed = jsonText.trim()
        if (trimmed.isEmpty()) return null
        val deckObj = when {
            trimmed.startsWith("[") -> {
                val arr = org.json.JSONArray(trimmed)
                if (arr.length() == 0) return null
                arr.optJSONObject(0) ?: return null
            }
            trimmed.startsWith("{") -> org.json.JSONObject(trimmed)
            else -> return null
        }

        val skill = deckObj.optJSONObject("skill")?.optString("name")?.trim()
            ?.takeIf { it.isNotEmpty() }
            ?: deckObj.optString("skill", "").trim()
        val autoName = deckObj.optJSONObject("deckType")?.optString("name")?.trim()
            ?.takeIf { it.isNotEmpty() }
            ?: deckObj.optString("title", "").trim()

        val mainNames = extractApiSectionCards(deckObj.optJSONArray("main"))
        val extraNames = extractApiSectionCards(deckObj.optJSONArray("extra"))
        if (mainNames.isEmpty() && extraNames.isEmpty()) return null

        val counts = linkedMapOf<String, Pair<String, Int>>()
        fun accumulate(list: List<Pair<String, Int>>) {
            for ((cardName, amt) in list) {
                val key = cardName.lowercase()
                val prev = counts[key]
                counts[key] = if (prev == null) cardName to amt else prev.first to (prev.second + amt)
            }
        }
        accumulate(mainNames)
        accumulate(extraNames)

        val mainSet = mainNames.map { it.first.lowercase() }.toSet()
        val entries = counts.values.map { (name, count) ->
            val rec = dbLookupByEn(name)
            val section = if (rec != null) {
                if (rec.isExtra) DeckSection.EXTRA else DeckSection.MAIN
            } else {
                if (name.lowercase() in mainSet) DeckSection.MAIN else DeckSection.EXTRA
            }
            CardEntry(
                id = rec?.id ?: 0,
                sc = rec?.sc ?: "",
                md = rec?.md ?: "",
                cn = rec?.cn ?: "",
                en = rec?.en ?: name,
                section = section,
                count = count,
            )
        }
        return ParsedDeckSource.CardList(cards = entries, autoSkill = skill, autoName = autoName)
    }

    private fun extractApiSectionCards(arr: org.json.JSONArray?): List<Pair<String, Int>> {
        if (arr == null) return emptyList()
        val out = ArrayList<Pair<String, Int>>(arr.length())
        for (i in 0 until arr.length()) {
            val item = arr.optJSONObject(i) ?: continue
            val cardName = item.optJSONObject("card")?.optString("name")?.trim()
                ?.takeIf { it.isNotEmpty() }
                ?: item.optString("name", "").trim()
            if (cardName.isEmpty()) continue
            val amount = item.optInt("amount", 1).coerceAtLeast(1)
            out.add(cardName to amount)
        }
        return out
    }

    private fun parseDlmHtmlFlex(
        html: String,
        dbLookupByEn: (String) -> CardDbRecord?,
    ): ParsedDeckSource.CardList? {
        val rawNames = CARD_HREF_FLEX_REGEX.findAll(html).mapNotNull { m ->
            val name = decodeHtmlAndUrl(m.groupValues[1]).trim()
            name.ifEmpty { null }
        }.toList()
        if (rawNames.isEmpty()) return null
        val counts = linkedMapOf<String, Pair<String, Int>>()
        for (n in rawNames) {
            val key = n.lowercase()
            val prev = counts[key]
            counts[key] = if (prev == null) n to 1 else prev.first to (prev.second + 1)
        }
        val entries = counts.values.map { (name, count) ->
            val rec = dbLookupByEn(name)
            CardEntry(
                id = rec?.id ?: 0,
                sc = rec?.sc ?: "",
                md = rec?.md ?: "",
                cn = rec?.cn ?: "",
                en = rec?.en ?: name,
                section = if (rec?.isExtra == true) DeckSection.EXTRA else DeckSection.MAIN,
                count = count,
            )
        }
        val rawSkill = SKILL_HREF_REGEX.find(html)?.groupValues?.get(1)?.let { decodeHtmlAndUrl(it) } ?: ""
        val rawTitle = TITLE_REGEX.find(html)?.groupValues?.get(1)?.let { unescapeHtmlEntities(it).trim() } ?: ""
        val autoName = DECK_TITLE_SUFFIX.replace(rawTitle, "").trim()
        return ParsedDeckSource.CardList(cards = entries, autoSkill = rawSkill, autoName = autoName)
    }

    private fun isChallengeHtml(html: String): Boolean {
        val head = html.take(4096)
        return "Just a moment..." in head ||
            "cf-browser-verification" in head ||
            "challenge-platform" in head
    }

    private suspend fun fetchUrlText(urlStr: String, timeoutMs: Long = 15_000L): String {
        return try {
            kotlinx.coroutines.withTimeout(timeoutMs) {
                fetchUrlTextCancellable(urlStr)
            }
        } catch (_: kotlinx.coroutines.TimeoutCancellationException) {
            throw IllegalStateException("请求卡组网页超时 (${timeoutMs / 1000}秒)，请检查网络或改用 ydke:// / .ydk")
        }
    }

    private suspend fun fetchUrlTextCancellable(urlStr: String): String {
        return kotlinx.coroutines.suspendCancellableCoroutine { cont ->
            val activeConn = java.util.concurrent.atomic.AtomicReference<HttpURLConnection?>(null)
            cont.invokeOnCancellation {
                activeConn.getAndSet(null)?.disconnect()
            }
            try {
                var current = urlStr
                var redirects = 0
                while (true) {
                    if (!cont.isActive) return@suspendCancellableCoroutine
                    val conn = (URL(current).openConnection() as HttpURLConnection).apply {
                        instanceFollowRedirects = false
                        connectTimeout = 10_000
                        readTimeout = 12_000
                        setRequestProperty("User-Agent", "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36")
                        setRequestProperty("Accept", "application/json,text/html,*/*;q=0.8")
                    }
                    activeConn.set(conn)
                    try {
                        val code = conn.responseCode
                        if (code in listOf(301, 302, 303, 307, 308)) {
                            val location = conn.getHeaderField("Location")
                            if (location.isNullOrBlank() || redirects >= 5) {
                                throw IllegalStateException("网页重定向过多或无效 (HTTP $code)")
                            }
                            current = URL(URL(current), location).toString()
                            redirects++
                            continue
                        }
                        if (code !in 200..299) {
                            throw IllegalStateException("访问网页失败 (HTTP $code)")
                        }
                        val text = conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                        if (cont.isActive) {
                            cont.resumeWith(Result.success(text))
                        }
                        return@suspendCancellableCoroutine
                    } finally {
                        activeConn.compareAndSet(conn, null)
                        conn.disconnect()
                    }
                }
            } catch (t: Throwable) {
                if (cont.isActive) {
                    cont.resumeWith(Result.failure(t))
                }
            }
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

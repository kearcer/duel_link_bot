package com.duellinks.deckimporter.engine

import com.duellinks.deckimporter.data.CardEntry

data class CharacterProfile(
    val name: String,
    val world: String,
    val aliases: List<String>,
    val bioAny: List<String>,
    val bioExclude: List<String> = emptyList(),
)

/**
 * Pure-Kotlin card name normalization, query generation, title matching,
 * and character bio disambiguation catalog (1:1 port of verified PC logic).
 */
object CharacterCatalog {

    val WORLD_ORDER: List<String> = listOf(
        "DM", "DSOD", "GX", "5D's", "ZEXAL", "ARC-V", "VRAINS", "SEVENS", "GO RUSH!!",
    )

    private val WORLD_ALIASES: Map<String, String> = mapOf(
        "dm" to "DM",
        "初代" to "DM",
        "游戏王" to "DM",
        "dsod" to "DSOD",
        "次元之暗面" to "DSOD",
        "剧场版" to "DSOD",
        "gx" to "GX",
        "5ds" to "5D's",
        "5d's" to "5D's",
        "5d" to "5D's",
        "zexal" to "ZEXAL",
        "arcv" to "ARC-V",
        "arc-v" to "ARC-V",
        "vrains" to "VRAINS",
        "sevens" to "SEVENS",
        "gorush" to "GO RUSH!!",
        "gorush!!" to "GO RUSH!!",
        "gorush!" to "GO RUSH!!",
    )

    private val OCR_RADICAL_FIXES: List<Pair<String, String>> = listOf(
        "钅艮" to "银", "氵可" to "河", "目艮" to "眼", "礻申" to "神", "礻巨" to "柜",
        "马奇" to "骑", "扌由" to "抽", "女那" to "娜", "釒刂" to "剑", "黑犬" to "默",
        "黑大" to "默", "日才" to "时", "自勹" to "的", "自勺" to "的", "刁、" to "小",
        "“卜" to "小", "米刂" to "术", "皇殳" to "毁", "廣" to "魔", "度" to "魔",
        "座" to "魔", "骈" to "骑", "乓" to "兵", "争默" to "静默", "工興" to "工具",
        "容岩" to "熔岩", "杰" to "态", "币" to "师", "阝可" to "阿",
    )

    private val STRIP_PUNCT_REGEX = Regex("""[\s・·\-－—–:：!！?？,，.。/／'"“”‘’()（）\[\]【】]""")
    private val QUOTE_REGEX = Regex("""[“”"'「」『』]""")
    private val SPLIT_TOKEN_REGEX = Regex("""[・·\-－—–:：\s]+""")
    private val GENERIC_PREFIX_REGEX = Regex("""^(编号\d+|no\.?\d+|[a-zA-Z]{1,2})$""", RegexOption.IGNORE_CASE)
    private val ASCII_PREFIX_REGEX = Regex("""^[A-Za-z：:·・\s]+""")

    val CHARACTER_PROFILES: List<CharacterProfile> = listOf(
        CharacterProfile("暗游戏", "DM", listOf("暗游戏", "法老王", "亚图姆", "yami yugi"), listOf("寄宿于其体内的王之魂", "另一个人格", "千年积木的灵魂"), listOf("将王之灵魂吸收进了体内", "为了选")),
        CharacterProfile("武藤游戏", "DM", listOf("武藤游戏", "表游戏", "yugi muto"), listOf("将王之灵魂吸收进了体内", "完成了千年积木", "为了选"), listOf("寄宿于其体内的王之魂")),
        CharacterProfile("海马濑人", "DM", listOf("海马濑人", "海马", "社长", "seto kaiba"), listOf("海马集团", "海马娱乐集团", "史上最伟大的决斗者"), listOf("海马濑人的弟弟", "木马", "圭平")),
        CharacterProfile("城之内克也", "DM", listOf("城之内克也", "城之内", "joey wheeler"), listOf("城之内克也", "城之内", "时间魔术师", "真红眼黑龙"), listOf("昆虫羽蛾", "恐龙龙崎", "海马集团", "孔雀舞")),
        CharacterProfile("孔雀舞", "DM", listOf("孔雀舞", "mai valentine"), listOf("孔雀舞", "鹰身女郎", "神鹰女郎", "亚马逊")),
        CharacterProfile("真崎杏子", "DM", listOf("真崎杏子", "杏子", "tea gardner"), listOf("真崎杏子，", "今年16岁", "黑魔导女孩贤者的宝石", "舞蹈"), listOf("千年积木")),
        CharacterProfile("昆虫羽蛾", "DM", listOf("昆虫羽蛾", "羽蛾", "weevil"), listOf("昆虫羽蛾", "昆虫卡组")),
        CharacterProfile("恐龙龙崎", "DM", listOf("恐龙龙崎", "龙崎", "rex raptor"), listOf("恐龙龙崎", "屈居亚军")),
        CharacterProfile("梶木渔太", "DM", listOf("梶木渔太", "渔太", "mako tsunami"), listOf("梶木渔太", "海卡组", "海洋", "渔夫")),
        CharacterProfile("暗貘良", "DM", listOf("暗貘良", "貘良", "yami bakura"), listOf("暗貘良", "千年智慧轮中的邪灵")),
        CharacterProfile("盗贼基斯", "DM", listOf("盗贼基斯", "基斯", "bandit keith"), listOf("盗贼基斯", "左轮枪龙")),
        CharacterProfile("伊西丝·伊修达尔", "DM", listOf("伊西丝", "伊西丝·伊修达尔", "ishizu"), listOf("伊西丝", "千年首饰", "预知未来"), listOf("古鲁斯", "利希德")),
        CharacterProfile("利希德", "DM", listOf("利希德", "odion"), listOf("利希德", "陷阱卡组", "守墓"), listOf("古鲁斯", "伊西丝")),
        CharacterProfile("帕加索斯", "DM", listOf("帕加索斯", "帕加索斯·J·克罗佛德", "贝卡斯", "pegasus"), listOf("帕加索斯", "卡通", "千年眼", "国际幻象社")),
        CharacterProfile("暗马利克", "DM", listOf("暗马利克", "yami marik"), listOf("暗马利克", "黑暗人格", "太阳神的翼神龙")),
        CharacterProfile("马利克·伊修达尔", "DM", listOf("马利克", "马利克·伊修达尔", "marik"), listOf("古鲁斯", "GHOULS", "守墓的一族", "马利克"), listOf("暗马利克", "黑暗人格")),
        CharacterProfile("海马木马", "DM", listOf("海马木马", "木马", "海马圭平", "mokuba"), listOf("海马木马", "木马", "海马濑人的弟弟", "副社长")),
        CharacterProfile("游城十代", "GX", listOf("游城十代", "十代", "jaden yuki"), listOf("游城十代", "元素英雄", "奥西里斯红"), listOf("尤贝尔")),
        CharacterProfile("万丈目准", "GX", listOf("万丈目准", "万丈目", "chazz"), listOf("万丈目", "武装龙", "扰乱")),
        CharacterProfile("天上院明日香", "GX", listOf("天上院明日香", "明日香", "alexis"), listOf("明日香", "电子天使")),
        CharacterProfile("丸藤亮", "GX", listOf("丸藤亮", "凯撒亮", "电子龙", "zane"), listOf("丸藤亮", "电子流", "电子终结龙", "凯撒")),
        CharacterProfile("爱德·菲尼克斯", "GX", listOf("爱德", "爱德·菲尼克斯", "aster"), listOf("爱德", "命运英雄")),
        CharacterProfile("尤贝尔", "GX", listOf("尤贝尔", "yubel"), listOf("尤贝尔")),
        CharacterProfile("不动游星", "5D's", listOf("不动游星", "游星", "yusei"), listOf("不动游星", "星尘龙", "加速同步", "5D's队"), listOf("乌鸦", "杰克", "黑翼龙")),
        CharacterProfile("杰克·阿特拉斯", "5D's", listOf("杰克", "杰克·阿特拉斯", "jack atlas"), listOf("杰克·阿特拉斯", "红莲魔龙", "绝对王者"), listOf("乌鸦", "黑翼龙")),
        CharacterProfile("乌鸦·霍根", "5D's", listOf("乌鸦", "乌鸦·霍根", "克罗", "crow"), listOf("乌鸦", "黑羽", "黑翼龙")),
        CharacterProfile("十六夜秋", "5D's", listOf("十六夜秋", "秋", "akiza"), listOf("十六夜秋", "黑蔷薇龙", "黑玫瑰龙")),
        CharacterProfile("九十九游马", "ZEXAL", listOf("九十九游马", "游马", "游马与星光体", "yuma"), listOf("九十九游马", "游马", "希望皇霍普", "星光体")),
        CharacterProfile("天城快斗", "ZEXAL", listOf("天城快斗", "快斗", "kite"), listOf("天城快斗", "快斗", "银河眼光子龙")),
        CharacterProfile("神代凌牙", "ZEXAL", listOf("神代凌牙", "鲨鱼", "凌牙", "shark"), listOf("神代凌牙", "鲨鱼")),
        CharacterProfile("榊游矢", "ARC-V", listOf("榊游矢", "游矢", "yuya"), listOf("榊游矢", "异色眼灵摆龙", "娱乐伙伴")),
        CharacterProfile("赤马零儿", "ARC-V", listOf("赤马零儿", "零儿", "declan"), listOf("赤马零儿", "DDD", "异次元")),
        CharacterProfile("Playmaker", "VRAINS", listOf("playmaker", "藤木游作", "游作", "playmaker和ai"), listOf("Playmaker", "藤木游作", "解码语者", "防火龙", "电子界")),
        CharacterProfile("左轮", "VRAINS", listOf("左轮", "鸿上了见", "varis", "revolver"), listOf("左轮", "鸿上了见", "装弹枪管龙", "枪弹")),
        CharacterProfile("Soulburner", "VRAINS", listOf("soulburner", "穗村尊", "转生炎兽"), listOf("Soulburner", "穗村尊", "转生炎兽")),
    )

    val COMMON_CHARACTER_NAMES: List<String> = CHARACTER_PROFILES.map { it.name }

    fun normalizeWorldName(world: String): String {
        val w = world.trim()
        if (w.isEmpty() || w in setOf("自动", "auto", "Auto", "AUTO", "全系列")) return ""
        if (w in setOf("当前人物", "当前角色", "current")) return "CURRENT"
        val key = w.lowercase().replace(" ", "")
        WORLD_ALIASES[key]?.let { return it }
        WORLD_ORDER.firstOrNull { it.equals(w, ignoreCase = true) }?.let { return it }
        return w
    }

    fun normalizeCardName(name: String): String {
        if (name.isEmpty()) return ""
        val sb = StringBuilder(name.length)
        for (ch in name) {
            val code = ch.code
            if (code in 0xFF01..0xFF5E) sb.append((code - 0xFEE0).toChar()) else sb.append(ch)
        }
        var s = sb.toString().lowercase()
        for ((bad, good) in OCR_RADICAL_FIXES) {
            s = s.replace(bad, good)
        }
        return STRIP_PUNCT_REGEX.replace(s, "")
    }

    fun resolveProfile(characterName: String, worldHint: String = ""): CharacterProfile? {
        val target = normalizeCardName(characterName)
        if (target.isEmpty()) return null
        val normWorld = normalizeWorldName(worldHint)

        var candidates = CHARACTER_PROFILES.filter { prof ->
            prof.aliases.any { normalizeCardName(it) == target }
        }
        if (candidates.isEmpty() && target.length >= 2) {
            candidates = CHARACTER_PROFILES.filter { prof ->
                prof.aliases.any { alias ->
                    val na = normalizeCardName(alias)
                    target in na || na in target
                }
            }
        }
        if (candidates.isEmpty()) return null
        if (normWorld.isNotEmpty() && normWorld != "CURRENT") {
            candidates.firstOrNull { it.world.equals(normWorld, ignoreCase = true) }?.let { return it }
        }
        return candidates.first()
    }

    fun matchesCharacterText(
        banner: String,
        bio: String,
        characterName: String,
        profile: CharacterProfile?,
    ): Pair<Boolean, String> {
        val normTarget = normalizeCardName(characterName)
        val normBanner = normalizeCardName(banner)
        val normBio = normalizeCardName(bio)

        if (profile != null) {
            for (ex in profile.bioExclude) {
                val nex = normalizeCardName(ex)
                if (nex.isNotEmpty() && nex in normBio) {
                    return false to "banner='$banner' excluded_by='$ex'"
                }
            }
            for (alias in profile.aliases) {
                val na = normalizeCardName(alias)
                if (na.isNotEmpty() && normBanner.isNotEmpty() && (na == normBanner || (na.length >= 2 && na in normBanner))) {
                    return true to "banner='$banner'"
                }
            }
            for (anchor in profile.bioAny) {
                val na = normalizeCardName(anchor)
                if (na.isNotEmpty() && na in normBio) {
                    return true to "bio_anchor='$anchor'"
                }
            }
            return false to "banner='$banner' bio='${bio.take(28)}'"
        }

        if (normTarget.isNotEmpty() && normBanner.isNotEmpty()) {
            if (normTarget == normBanner || (normTarget.length >= 2 && normTarget in normBanner)) {
                return true to "banner='$banner'"
            }
            if (normTarget.length >= 3 && similarityRatio(normTarget, normBanner) >= 0.72) {
                return true to "banner_fuzzy='$banner'"
            }
        }
        if (normTarget.isNotEmpty() && normBio.isNotEmpty() && normTarget in normBio) {
            val pos = normBio.indexOf(normTarget)
            var cnt = 0
            var idx = 0
            while (true) {
                val next = normBio.indexOf(normTarget, idx)
                if (next < 0) break
                cnt++
                idx = next + normTarget.length
            }
            if (pos <= 40 || cnt >= 2 || normTarget.length >= 3) {
                return true to "bio_match(pos=$pos,cnt=$cnt)"
            }
        }
        return false to "banner='$banner' bio='${bio.take(28)}'"
    }

    fun buildSearchQueries(card: CardEntry): List<String> {
        val queries = mutableListOf<String>()
        fun add(q: String) {
            val t = q.trim()
            if (t.isNotEmpty() && t !in queries) queries.add(t)
        }
        add(card.sc)
        add(card.md)
        for (src in listOf(card.sc, card.md)) {
            val stripped = QUOTE_REGEX.replace(src, "").trim()
            if (stripped.isNotEmpty() && stripped != src) add(stripped)
        }
        for (src in listOf(card.sc, card.md, card.cn)) {
            if (src.isBlank()) continue
            val parts = SPLIT_TOKEN_REGEX.split(src).map { it.trim() }.filter { it.length >= 2 }
            if (parts.size >= 2) {
                for (p in parts.sortedByDescending { it.length }) {
                    if (!GENERIC_PREFIX_REGEX.matches(p)) add(p)
                }
            }
            if (src.any { it in "：:－・" }) {
                val noPrefix = ASCII_PREFIX_REGEX.replace(src, "").trim()
                if (noPrefix.length >= 3) add(noPrefix)
            }
        }
        add(card.cn)
        return queries
    }

    fun isCardTitleMatch(ocrTitle: String, card: CardEntry): Pair<Boolean, Double> {
        val normOcr = normalizeCardName(ocrTitle)
        if (normOcr.isEmpty()) return false to 0.0
        val candidates = listOf(card.sc, card.md, card.cn)
        var best = 0.0
        var maxLen = 0
        for (cand in candidates) {
            val nc = normalizeCardName(cand)
            if (nc.isEmpty()) continue
            if (nc.length > maxLen) maxLen = nc.length
            if (normOcr == nc) return true to 1.0
            val r = similarityRatio(normOcr, nc)
            if (r > best) best = r
        }
        val threshold = if (maxLen >= 6) 0.56 else 0.65
        return (best >= threshold) to best
    }

    /**
     * LCS-based sequence similarity ratio (equivalent to Python's difflib.SequenceMatcher.ratio()).
     */
    fun similarityRatio(a: String, b: String): Double {
        if (a.isEmpty() && b.isEmpty()) return 1.0
        if (a.isEmpty() || b.isEmpty()) return 0.0
        val m = a.length
        val n = b.length
        var prev = IntArray(n + 1)
        var curr = IntArray(n + 1)
        for (i in 1..m) {
            val ca = a[i - 1]
            for (j in 1..n) {
                curr[j] = if (ca == b[j - 1]) {
                    prev[j - 1] + 1
                } else {
                    maxOf(prev[j], curr[j - 1])
                }
            }
            val tmp = prev
            prev = curr
            curr = tmp
        }
        val lcs = prev[n]
        return (2.0 * lcs) / (m + n).toDouble()
    }
}

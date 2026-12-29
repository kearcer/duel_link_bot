package com.duellinks.deckimporter.data

enum class DeckSection { MAIN, EXTRA }

enum class OverwritePolicy(val code: String, val label: String) {
    ASK("ask", "每次询问（提醒占用并选择）"),
    ALWAYS_OVERWRITE("always_overwrite", "始终覆盖（清空并替换）"),
    NEVER_OVERWRITE("never_overwrite", "始终不覆盖（检测到占用直接跳过）");

    companion object {
        fun fromCode(code: String?): OverwritePolicy =
            entries.firstOrNull { it.code == code } ?: ASK
    }
}

enum class OccupiedDecision {
    OVERWRITE_ONCE,
    ALWAYS_OVERWRITE,
    SKIP_ONCE,
    NEVER_OVERWRITE,
}

data class CardEntry(
    val id: Int,
    val sc: String,
    val md: String,
    val cn: String,
    val en: String,
    val section: DeckSection,
    val count: Int,
) {
    val displayName: String
        get() = sc.ifBlank { md.ifBlank { cn.ifBlank { en.ifBlank { id.toString() } } } }
}

sealed class ParsedDeckSource {
    /** Official Konami share link (https://duellinks.konami.net/att/...) -> 1-tap instant launch */
    data class KonamiOfficialLink(val url: String) : ParsedDeckSource()

    /** Parsed card list from DLM URL, ydke://, or .ydk file */
    data class CardList(
        val cards: List<CardEntry>,
        val autoSkill: String,
        val autoName: String,
    ) : ParsedDeckSource()
}

data class OccupiedSlotInfo(
    val world: String,
    val character: String,
    val slotIndex: Int,
    val useCurrentEditor: Boolean,
    val existingName: String,
    val mainCount: Int,
    val extraCount: Int,
    val newName: String,
)

data class ImportConfig(
    val source: String = "",
    val world: String = "自动",
    val character: String = "",
    val slotIndex: Int = 2,
    val useCurrentEditor: Boolean = false,
    val deckName: String = "",
    val skill: String = "",
    val importSkill: Boolean = true,
    val autoSave: Boolean = true,
    val overwritePolicy: OverwritePolicy = OverwritePolicy.ASK,
    val updateMirror: String = "",
)

data class ImportResult(
    val status: String, // "ok" | "partial" | "skipped_occupied" | "official_link_launched"
    val character: String,
    val slotIndex: Int,
    val deckName: String,
    val skill: String,
    val skillOk: Boolean,
    val totalUnique: Int,
    val totalCards: Int,
    val succeeded: Int,
    val failed: List<CardEntry>,
    val finalMain: Int?,
    val finalExtra: Int?,
    val elapsedSec: Double,
    val occupiedInfo: OccupiedSlotInfo? = null,
    val effectivePolicy: OverwritePolicy = OverwritePolicy.ASK,
)

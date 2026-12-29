package com.duellinks.deckimporter.data

import android.content.Context
import com.duellinks.core.updater.DataAssetUpdater
import org.json.JSONObject

/**
 * Resolves English or Chinese skill names to ordered Chinese/raw search keywords
 * using `skill_name_map.json` (preferring hot-updated file over bundled APK asset).
 */
class SkillMapper(private val context: Context) {
    private val hotUpdater = DataAssetUpdater(context)

    @Volatile
    private var cachedMap: Map<String, List<String>>? = null

    fun loadMap(): Map<String, List<String>> {
        cachedMap?.let { return it }
        val text = try {
            val hot = hotUpdater.getHotAssetFile(ASSET_NAME)
            if (hot != null) {
                hot.readText(Charsets.UTF_8)
            } else {
                context.assets.open(ASSET_NAME).bufferedReader(Charsets.UTF_8).use { it.readText() }
            }
        } catch (_: Exception) {
            return emptyMap()
        }
        return parseSkillMapJson(text).also { cachedMap = it }
    }

    fun resolveKeywords(skillInput: String): List<String> {
        val s = skillInput.trim()
        if (s.isEmpty()) return emptyList()
        val map = loadMap()
        val out = mutableListOf<String>()
        map[s.lowercase()]?.forEach { if (it.isNotBlank() && it !in out) out.add(it) }
        if (s !in out) out.add(s)
        return out
    }

    companion object {
        const val ASSET_NAME = "skill_name_map.json"

        fun parseSkillMapJson(jsonText: String): Map<String, List<String>> {
            val obj = JSONObject(jsonText)
            val result = mutableMapOf<String, List<String>>()
            val keys = obj.keys()
            while (keys.hasNext()) {
                val key = keys.next()
                val v = obj.opt(key)
                val list = when (v) {
                    is String -> listOf(v)
                    is org.json.JSONArray -> (0 until v.length()).mapNotNull { i -> v.optString(i).takeIf { it.isNotBlank() } }
                    else -> emptyList()
                }
                if (list.isNotEmpty()) {
                    result[key.lowercase()] = list
                }
            }
            return result
        }
    }
}

package com.duellinks.deckimporter.data

import android.content.Context
import com.duellinks.core.updater.DataAssetUpdater
import org.json.JSONObject
import java.io.InputStream
import java.util.zip.ZipInputStream

data class CardDbRecord(
    val id: Int,
    val sc: String,
    val md: String,
    val cn: String,
    val en: String,
    val isExtra: Boolean,
)

/**
 * Lazy-loaded offline 14,490+ card database backed by `ygocdb_cards.zip`.
 * Prefers hot-updated file in `files/hot_assets/ygocdb_cards.zip` over bundled APK asset.
 */
class CardDatabase(private val context: Context) {
    private val hotUpdater = DataAssetUpdater(context)

    @Volatile
    private var byId: Map<Int, CardDbRecord>? = null

    @Volatile
    private var byEnLower: Map<String, CardDbRecord>? = null

    @Synchronized
    fun ensureLoaded() {
        if (byId != null && byEnLower != null) return
        val hotFile = hotUpdater.getHotAssetFile(ASSET_NAME)
        val stream: InputStream = if (hotFile != null) {
            hotFile.inputStream()
        } else {
            context.assets.open(ASSET_NAME)
        }
        stream.use { loadFromZipStream(it) }
    }

    @Synchronized
    fun invalidate() {
        byId = null
        byEnLower = null
    }

    fun lookupById(id: Int): CardDbRecord? {
        ensureLoaded()
        return byId?.get(id)
    }

    fun lookupByEnglish(enName: String): CardDbRecord? {
        ensureLoaded()
        return byEnLower?.get(enName.trim().lowercase())
    }

    fun loadedCount(): Int {
        ensureLoaded()
        return byId?.size ?: 0
    }

    internal fun loadFromZipStream(zipStream: InputStream) {
        val jsonText = ZipInputStream(zipStream).use { zis ->
            var text: String? = null
            while (true) {
                val entry = zis.nextEntry ?: break
                if (entry.name.endsWith("cards.json")) {
                    text = zis.bufferedReader(Charsets.UTF_8).readText()
                    break
                }
            }
            text ?: throw IllegalStateException("ygocdb_cards.zip 中未找到 cards.json")
        }
        loadFromJsonString(jsonText)
    }

    internal fun loadFromJsonString(jsonText: String) {
        val root = JSONObject(jsonText)
        val idMap = HashMap<Int, CardDbRecord>(16000)
        val enMap = HashMap<String, CardDbRecord>(16000)
        val keys = root.keys()
        while (keys.hasNext()) {
            val k = keys.next()
            val item = root.optJSONObject(k) ?: continue
            val cid = item.optInt("id", 0)
            if (cid <= 0) continue
            val dataObj = item.optJSONObject("data")
            val ctype = dataObj?.optInt("type", 0) ?: 0
            // Fusion (0x40) | Synchro (0x2000) | Xyz (0x800000) | Link (0x4000000)
            val isExtra = (ctype and (0x40 or 0x2000 or 0x800000 or 0x4000000)) != 0
            val rec = CardDbRecord(
                id = cid,
                sc = item.optString("sc_name", ""),
                md = item.optString("md_name", ""),
                cn = item.optString("cn_name", ""),
                en = item.optString("en_name", ""),
                isExtra = isExtra,
            )
            idMap[cid] = rec
            val enLow = rec.en.trim().lowercase()
            if (enLow.isNotEmpty()) {
                enMap[enLow] = rec
            }
        }
        byId = idMap
        byEnLower = enMap
    }

    companion object {
        const val ASSET_NAME = "ygocdb_cards.zip"
    }
}

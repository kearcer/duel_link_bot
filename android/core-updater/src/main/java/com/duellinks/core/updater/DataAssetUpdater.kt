package com.duellinks.core.updater

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File

/**
 * Downloads and caches hot-updatable data assets (`ygocdb_cards.zip`, `skill_name_map.json`)
 * inside `files/hot_assets/` so new card boxes and skills can be refreshed without reinstalling the APK.
 */
class DataAssetUpdater(private val context: Context) {

    private val hotDir: File
        get() = File(context.filesDir, "hot_assets").apply { mkdirs() }

    fun getHotAssetFile(fileName: String): File? {
        val f = File(hotDir, fileName)
        return if (f.isFile && f.length() > 0L) f else null
    }

    suspend fun updateAsset(
        fileName: String,
        rawUrl: String,
        expectedSha256: String = "",
        mirrorPrefix: String = "",
        onProgress: (Long, Long) -> Unit = { _, _ -> },
    ): File = withContext(Dispatchers.IO) {
        val url = MirrorUrlRewriter.apply(rawUrl, mirrorPrefix)
        val tmp = File(hotDir, "$fileName.part")
        val target = File(hotDir, fileName)
        val actualSha = AppUpdater.downloadFileWithSha256(url, tmp, onProgress)
        if (expectedSha256.isNotBlank() && actualSha != expectedSha256.lowercase()) {
            tmp.delete()
            throw IllegalStateException("$fileName 校验失败")
        }
        if (target.exists()) target.delete()
        if (!tmp.renameTo(target)) {
            tmp.copyTo(target, overwrite = true)
            tmp.delete()
        }
        target
    }
}

package com.duellinks.core.updater

import org.json.JSONObject

data class UpdateManifest(
    val appId: String,
    val versionCode: Int,
    val versionName: String,
    val apkUrl: String,
    val sha256: String,
    val changelog: String,
    val cardsDbUrl: String = "",
    val cardsDbSha256: String = "",
    val skillMapUrl: String = "",
) {
    fun isNewerThan(currentVersionCode: Int): Boolean = versionCode > currentVersionCode

    companion object {
        fun parse(jsonText: String): UpdateManifest {
            val obj = JSONObject(jsonText)
            return UpdateManifest(
                appId = obj.optString("appId", ""),
                versionCode = obj.getInt("versionCode"),
                versionName = obj.getString("versionName"),
                apkUrl = obj.getString("apkUrl"),
                sha256 = obj.optString("sha256", "").lowercase(),
                changelog = obj.optString("changelog", ""),
                cardsDbUrl = obj.optString("cardsDbUrl", ""),
                cardsDbSha256 = obj.optString("cardsDbSha256", "").lowercase(),
                skillMapUrl = obj.optString("skillMapUrl", ""),
            )
        }
    }
}

sealed class UpdateCheckResult {
    data class Available(val manifest: UpdateManifest) : UpdateCheckResult()
    data class UpToDate(val currentVersionName: String, val manifest: UpdateManifest) : UpdateCheckResult()
    data class Failed(val reason: String) : UpdateCheckResult()
}

object MirrorUrlRewriter {
    /**
     * Applies an optional GitHub proxy mirror prefix (e.g. "https://ghfast.top/") to GitHub URLs
     * so users in regions with slow direct GitHub access can download smoothly.
     */
    fun apply(rawUrl: String, mirrorPrefix: String): String {
        val url = rawUrl.trim()
        val prefix = mirrorPrefix.trim()
        if (url.isEmpty() || prefix.isEmpty()) return url
        if (!url.startsWith("https://github.com/") && !url.startsWith("https://raw.githubusercontent.com/")) {
            return url
        }
        val normPrefix = if (prefix.endsWith("/")) prefix else "$prefix/"
        return if (url.startsWith(normPrefix)) url else "$normPrefix$url"
    }
}

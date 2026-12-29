package com.duellinks.core.updater

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.core.content.FileProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

/**
 * Shared in-app updater for both Android apps (Deck Importer & Auto-Farm).
 * Fetches `version.json` from GitHub Releases (with optional mirror prefix),
 * downloads the APK with streaming progress, verifies SHA-256, and launches Android package installer.
 */
class AppUpdater(
    private val context: Context,
    private val manifestUrl: String,
    private val currentVersionCode: Int,
    private val currentVersionName: String,
) {
    suspend fun checkForUpdate(mirrorPrefix: String = ""): UpdateCheckResult = withContext(Dispatchers.IO) {
        try {
            val url = MirrorUrlRewriter.apply(manifestUrl, mirrorPrefix)
            val body = httpGetString(url)
            val manifest = UpdateManifest.parse(body)
            if (manifest.isNewerThan(currentVersionCode)) {
                UpdateCheckResult.Available(manifest)
            } else {
                UpdateCheckResult.UpToDate(currentVersionName, manifest)
            }
        } catch (e: Exception) {
            UpdateCheckResult.Failed(e.message ?: "检查更新失败")
        }
    }

    suspend fun downloadApk(
        manifest: UpdateManifest,
        mirrorPrefix: String = "",
        onProgress: (downloadedBytes: Long, totalBytes: Long) -> Unit = { _, _ -> },
    ): File = withContext(Dispatchers.IO) {
        val dir = File(context.cacheDir, "updates").apply { mkdirs() }
        val target = File(dir, "update-${manifest.versionName}.apk")
        val tmp = File(dir, "update-${manifest.versionName}.apk.part")

        val downloadUrl = MirrorUrlRewriter.apply(manifest.apkUrl, mirrorPrefix)
        val sha = downloadFileWithSha256(downloadUrl, tmp, onProgress)
        if (manifest.sha256.isNotBlank() && sha != manifest.sha256.lowercase()) {
            tmp.delete()
            throw IllegalStateException("APK SHA-256 校验失败（期望 ${manifest.sha256.take(12)}，实际 ${sha.take(12)}）")
        }
        if (target.exists()) target.delete()
        if (!tmp.renameTo(target)) {
            tmp.copyTo(target, overwrite = true)
            tmp.delete()
        }
        target
    }

    fun canRequestPackageInstalls(): Boolean {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            context.packageManager.canRequestPackageInstalls()
        } else {
            true
        }
    }

    fun createInstallPermissionIntent(): Intent {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Intent(
                Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                Uri.parse("package:${context.packageName}"),
            ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        } else {
            Intent(Settings.ACTION_SECURITY_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
    }

    fun installApk(apkFile: File) {
        val uri = FileProvider.getUriForFile(
            context,
            "${context.packageName}.updater.fileprovider",
            apkFile,
        )
        val intent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "application/vnd.android.package-archive")
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        context.startActivity(intent)
    }

    companion object {
        internal fun httpGetString(urlStr: String, timeoutMs: Int = 15_000): String {
            val conn = (URL(urlStr).openConnection() as HttpURLConnection).apply {
                instanceFollowRedirects = true
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                setRequestProperty("User-Agent", "DuelLinksAndroidUpdater/1.0")
            }
            try {
                val code = conn.responseCode
                if (code !in 200..299) {
                    throw IllegalStateException("HTTP $code: $urlStr")
                }
                return conn.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
            } finally {
                conn.disconnect()
            }
        }

        internal fun downloadFileWithSha256(
            urlStr: String,
            dest: File,
            onProgress: (Long, Long) -> Unit,
            timeoutMs: Int = 30_000,
        ): String {
            val conn = (URL(urlStr).openConnection() as HttpURLConnection).apply {
                instanceFollowRedirects = true
                connectTimeout = timeoutMs
                readTimeout = timeoutMs
                setRequestProperty("User-Agent", "DuelLinksAndroidUpdater/1.0")
            }
            try {
                val code = conn.responseCode
                if (code !in 200..299) {
                    throw IllegalStateException("下载失败 HTTP $code")
                }
                val total = conn.contentLengthLong
                val digest = MessageDigest.getInstance("SHA-256")
                var downloaded = 0L
                val buf = ByteArray(16 * 1024)
                conn.inputStream.use { input ->
                    FileOutputStream(dest).use { output ->
                        while (true) {
                            val n = input.read(buf)
                            if (n <= 0) break
                            output.write(buf, 0, n)
                            digest.update(buf, 0, n)
                            downloaded += n
                            onProgress(downloaded, total)
                        }
                    }
                }
                return digest.digest().joinToString("") { "%02x".format(it) }
            } finally {
                conn.disconnect()
            }
        }
    }
}

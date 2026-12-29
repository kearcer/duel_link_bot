package com.duellinks.core.updater

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class UpdateModelsTest {

    @Test
    fun mirrorRewriterRewritesGithubUrlsOnly() {
        val gh = "https://github.com/kearcer/duel_link_bot/releases/latest/download/android-deck-version.json"
        assertEquals(
            "https://ghfast.top/$gh",
            MirrorUrlRewriter.apply(gh, "https://ghfast.top"),
        )
        val other = "https://example.com/a.apk"
        assertEquals(other, MirrorUrlRewriter.apply(other, "https://ghfast.top/"))
    }

    @Test
    fun manifestVersionComparisonWorks() {
        val m = UpdateManifest(
            appId = "com.duellinks.deckimporter",
            versionCode = 2,
            versionName = "1.0.1",
            apkUrl = "https://github.com/x/y/app.apk",
            sha256 = "abcd",
            changelog = "fix",
        )
        assertTrue(m.isNewerThan(1))
        assertFalse(m.isNewerThan(2))
        assertFalse(m.isNewerThan(3))
    }
}

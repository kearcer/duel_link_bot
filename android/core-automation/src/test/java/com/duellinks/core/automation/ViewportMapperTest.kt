package com.duellinks.core.automation

import org.junit.Assert.assertEquals
import org.junit.Test

class ViewportMapperTest {

    @Test
    fun exact9x16MapsFullScreen() {
        val vp = ViewportMapper.computeDefault(720, 1280)
        assertEquals(0, vp.left)
        assertEquals(0, vp.top)
        assertEquals(720, vp.width)
        assertEquals(1280, vp.height)
    }

    @Test
    fun tall20x9PhoneCentersVertically() {
        val vp = ViewportMapper.computeDefault(1080, 2400)
        assertEquals(0, vp.left)
        assertEquals(1080, vp.width)
        assertEquals(1920, vp.height)
        assertEquals(240, vp.top)
    }

    @Test
    fun detectFromRowLuminanceFindsLetterboxBars() {
        val h = 2400
        val lum = FloatArray(h) { y -> if (y in 200..2119) 120f else 2f }
        val vp = ViewportMapper.detectFromRowLuminance(1080, h, lum)
        assertEquals(0, vp.left)
        assertEquals(200, vp.top)
        assertEquals(1080, vp.width)
        assertEquals(1920, vp.height)
    }

    @Test
    fun detectFromRowLuminanceAppliesTopCutoutOnEdgeToEdge20x9() {
        val h = 3200
        val lum = FloatArray(h) { 80f }
        val vp = ViewportMapper.detectFromRowLuminance(1440, h, lum, safeTopInsetPx = 128)
        assertEquals(0, vp.left)
        assertEquals(128, vp.top)
        assertEquals(1440, vp.width)
        assertEquals(3072, vp.height)
    }
}

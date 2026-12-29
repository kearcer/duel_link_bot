package com.duellinks.core.automation

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.graphics.Path
import android.os.Bundle
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume
import kotlin.random.Random

/**
 * AccessibilityService providing non-root tap, swipe (with subtle natural jitter), and Unicode text injection
 * (direct ACTION_SET_TEXT with clipboard + ACTION_PASTE fallback).
 */
class BotAccessibilityService : AccessibilityService() {

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
        ExecutionControl.log("Accessibility", "无障碍服务已连接")
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        // Driven actively by vision/OCR rather than accessibility tree scraping
    }

    override fun onInterrupt() {
        ExecutionControl.log("Accessibility", "无障碍服务被系统中断")
    }

    override fun onDestroy() {
        if (instance === this) instance = null
        super.onDestroy()
    }

    suspend fun tap(x: Float, y: Float, jitterPx: Int = 3, durationMs: Long = 55L): Boolean {
        val jx = if (jitterPx > 0) Random.nextInt(-jitterPx, jitterPx + 1) else 0
        val jy = if (jitterPx > 0) Random.nextInt(-jitterPx, jitterPx + 1) else 0
        val tx = (x + jx).coerceAtLeast(1f)
        val ty = (y + jy).coerceAtLeast(1f)
        val path = Path().apply { moveTo(tx, ty) }
        val stroke = GestureDescription.StrokeDescription(path, 0L, durationMs.coerceAtLeast(30L))
        return dispatch(GestureDescription.Builder().addStroke(stroke).build())
    }

    suspend fun swipe(x1: Float, y1: Float, x2: Float, y2: Float, durationMs: Long = 420L): Boolean {
        val path = Path().apply {
            moveTo(x1.coerceAtLeast(1f), y1.coerceAtLeast(1f))
            lineTo(x2.coerceAtLeast(1f), y2.coerceAtLeast(1f))
        }
        val stroke = GestureDescription.StrokeDescription(path, 0L, durationMs.coerceIn(100L, 1500L))
        return dispatch(GestureDescription.Builder().addStroke(stroke).build())
    }

    /**
     * Copies [text] to Android clipboard and injects it into the currently focused EditText node if present
     * (Unity/Duel Links Android native IME edit bar exposes a standard editable AccessibilityNodeInfo!).
     */
    fun inputUnicodeText(text: String): Boolean {
        val cm = getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        cm.setPrimaryClip(ClipData.newPlainText("duel_links_query", text))

        val focused = findFocusedEditNode()
        if (focused != null) {
            try {
                val args = Bundle().apply {
                    putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text)
                }
                if (focused.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)) {
                    return true
                }
                // Fallback: clear & paste from clipboard
                if (focused.performAction(AccessibilityNodeInfo.ACTION_PASTE)) {
                    return true
                }
            } finally {
                @Suppress("DEPRECATION")
                focused.recycle()
            }
        }
        return false
    }

    private fun findFocusedEditNode(): AccessibilityNodeInfo? {
        val focus = findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
        if (focus != null && focus.isEditable) return focus
        focus?.let {
            @Suppress("DEPRECATION")
            it.recycle()
        }
        for (win in windows) {
            val root = win.root ?: continue
            val hit = searchEditable(root)
            if (hit != null) return hit
            @Suppress("DEPRECATION")
            root.recycle()
        }
        return null
    }

    private fun searchEditable(node: AccessibilityNodeInfo): AccessibilityNodeInfo? {
        if (node.isEditable && node.isFocused) return node
        for (i in 0 until node.childCount) {
            val child = node.getChild(i) ?: continue
            val found = searchEditable(child)
            if (found != null) return found
            @Suppress("DEPRECATION")
            child.recycle()
        }
        return null
    }

    private suspend fun dispatch(gesture: GestureDescription): Boolean =
        suspendCancellableCoroutine { cont ->
            val accepted = dispatchGesture(
                gesture,
                object : GestureResultCallback() {
                    override fun onCompleted(gestureDescription: GestureDescription?) {
                        if (cont.isActive) cont.resume(true)
                    }

                    override fun onCancelled(gestureDescription: GestureDescription?) {
                        if (cont.isActive) cont.resume(false)
                    }
                },
                null,
            )
            if (!accepted && cont.isActive) {
                cont.resume(false)
            }
        }

    companion object {
        @Volatile
        var instance: BotAccessibilityService? = null
            private set

        fun isConnected(): Boolean = instance != null
    }
}

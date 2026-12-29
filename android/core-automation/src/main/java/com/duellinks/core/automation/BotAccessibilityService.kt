package com.duellinks.core.automation

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.AccessibilityServiceInfo
import android.accessibilityservice.GestureDescription
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.graphics.Path
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import kotlin.coroutines.resume
import kotlin.random.Random

enum class GestureOutcome {
    COMPLETED,
    CANCELLED,
    REJECTED,
    TIMEOUT,
}

/**
 * AccessibilityService providing non-root tap, swipe (with subtle natural jitter), and Unicode text injection
 * (direct ACTION_SET_TEXT with clipboard + ACTION_PASTE fallback).
 */
class BotAccessibilityService : AccessibilityService() {

    private val mainHandler by lazy { Handler(Looper.getMainLooper()) }

    override fun onServiceConnected() {
        super.onServiceConnected()
        instance = this
        val caps = serviceInfo?.capabilities ?: 0
        val canGesture = (caps and AccessibilityServiceInfo.CAPABILITY_CAN_PERFORM_GESTURES) != 0
        val canRetrieve = (caps and AccessibilityServiceInfo.CAPABILITY_CAN_RETRIEVE_WINDOW_CONTENT) != 0
        ExecutionControl.log(
            "Accessibility",
            "无障碍服务已连接 (canGesture=$canGesture, canRetrieve=$canRetrieve, caps=0x${caps.toString(16)})",
        )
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

    suspend fun tap(x: Float, y: Float, jitterPx: Int = 3, durationMs: Long = 80L): Boolean {
        return tapWithResult(x, y, jitterPx, durationMs) == GestureOutcome.COMPLETED
    }

    suspend fun tapWithResult(x: Float, y: Float, jitterPx: Int = 3, durationMs: Long = 80L): GestureOutcome {
        val jx = if (jitterPx > 0) Random.nextInt(-jitterPx, jitterPx + 1) else 0
        val jy = if (jitterPx > 0) Random.nextInt(-jitterPx, jitterPx + 1) else 0
        val tx = (x + jx).coerceAtLeast(1f)
        val ty = (y + jy).coerceAtLeast(1f)
        val dur = durationMs.coerceAtLeast(40L)
        val path = Path().apply {
            moveTo(tx, ty)
            lineTo(tx, ty + 1f)
        }
        val stroke = GestureDescription.StrokeDescription(path, 0L, dur)
        return dispatch(GestureDescription.Builder().addStroke(stroke).build(), dur)
    }

    suspend fun swipe(x1: Float, y1: Float, x2: Float, y2: Float, durationMs: Long = 420L): Boolean {
        return swipeWithResult(x1, y1, x2, y2, durationMs) == GestureOutcome.COMPLETED
    }

    suspend fun swipeWithResult(
        x1: Float,
        y1: Float,
        x2: Float,
        y2: Float,
        durationMs: Long = 420L,
    ): GestureOutcome {
        val dur = durationMs.coerceIn(100L, 1500L)
        val path = Path().apply {
            moveTo(x1.coerceAtLeast(1f), y1.coerceAtLeast(1f))
            lineTo(x2.coerceAtLeast(1f), y2.coerceAtLeast(1f))
        }
        val stroke = GestureDescription.StrokeDescription(path, 0L, dur)
        return dispatch(GestureDescription.Builder().addStroke(stroke).build(), dur)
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

    private suspend fun dispatch(gesture: GestureDescription, expectedDurationMs: Long): GestureOutcome {
        val timeoutMs = (expectedDurationMs + 2500L).coerceAtLeast(3000L)
        val outcome = withTimeoutOrNull(timeoutMs) {
            suspendCancellableCoroutine<GestureOutcome> { cont ->
                val runnable = Runnable {
                    if (!cont.isActive) return@Runnable
                    try {
                        val accepted = dispatchGesture(
                            gesture,
                            object : GestureResultCallback() {
                                override fun onCompleted(gestureDescription: GestureDescription?) {
                                    if (cont.isActive) cont.resume(GestureOutcome.COMPLETED)
                                }

                                override fun onCancelled(gestureDescription: GestureDescription?) {
                                    if (cont.isActive) cont.resume(GestureOutcome.CANCELLED)
                                }
                            },
                            mainHandler,
                        )
                        if (!accepted && cont.isActive) {
                            cont.resume(GestureOutcome.REJECTED)
                        }
                    } catch (_: Throwable) {
                        if (cont.isActive) cont.resume(GestureOutcome.REJECTED)
                    }
                }
                if (Looper.myLooper() == Looper.getMainLooper()) {
                    runnable.run()
                } else if (!mainHandler.post(runnable) && cont.isActive) {
                    cont.resume(GestureOutcome.REJECTED)
                }
            }
        } ?: GestureOutcome.TIMEOUT

        when (outcome) {
            GestureOutcome.COMPLETED -> Unit
            GestureOutcome.CANCELLED -> ExecutionControl.log("Accessibility", "无障碍手势被系统取消 (onCancelled)")
            GestureOutcome.REJECTED -> ExecutionControl.log("Accessibility", "系统拒绝执行手势 (dispatchGesture=false)")
            GestureOutcome.TIMEOUT -> ExecutionControl.log("Accessibility", "无障碍手势回调超时 (${timeoutMs}ms)，继续后续检测")
        }
        return outcome
    }

    companion object {
        @Volatile
        var instance: BotAccessibilityService? = null
            private set

        fun isConnected(): Boolean = instance != null
    }
}

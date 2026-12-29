package com.duellinks.core.automation

import android.graphics.Bitmap
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.text.TextRecognition
import com.google.mlkit.vision.text.TextRecognizer
import com.google.mlkit.vision.text.chinese.ChineseTextRecognizerOptions
import kotlinx.coroutines.tasks.await
import kotlinx.coroutines.withTimeout

data class OcrLine(
    val text: String,
    val centerX: Float,
    val centerY: Float,
)

/**
 * Offline Simplified/Traditional Chinese + English OCR powered by Google ML Kit Text Recognition.
 * Runs 100% on-device with zero network usage.
 */
class OcrEngine {
    private val recognizer: TextRecognizer =
        TextRecognition.getClient(ChineseTextRecognizerOptions.Builder().build())

    suspend fun recognizeLines(crop: Bitmap, upscale: Int = 1): List<OcrLine> {
        val needScale = upscale > 1 && maxOf(crop.width, crop.height) < 900
        val inputBmp = if (needScale) {
            Bitmap.createScaledBitmap(crop, crop.width * upscale, crop.height * upscale, true)
        } else {
            crop
        }
        val scaleF = if (needScale) upscale.toFloat() else 1f
        return try {
            val result = withTimeout(10_000L) {
                recognizer.process(InputImage.fromBitmap(inputBmp, 0)).await()
            }
            val lines = mutableListOf<OcrLine>()
            for (block in result.textBlocks) {
                for (line in block.lines) {
                    val box = line.boundingBox ?: continue
                    val txt = line.text.trim()
                    if (txt.isEmpty()) continue
                    lines.add(
                        OcrLine(
                            text = txt,
                            centerX = box.exactCenterX() / scaleF,
                            centerY = box.exactCenterY() / scaleF,
                        )
                    )
                }
            }
            lines.sortedBy { it.centerY }
        } finally {
            if (needScale && inputBmp !== crop) {
                inputBmp.recycle()
            }
        }
    }

    suspend fun recognizeCompactText(crop: Bitmap, upscale: Int = 1): String {
        val lines = recognizeLines(crop, upscale)
        return lines.joinToString("") { it.text.replace(" ", "") }
    }

    fun close() {
        recognizer.close()
    }
}

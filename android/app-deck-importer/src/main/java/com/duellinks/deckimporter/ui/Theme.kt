package com.duellinks.deckimporter.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

object DeckColors {
    val BgRoot = Color(0xFF121A24)
    val BgCard = Color(0xFF1C2736)
    val BgCardAlt = Color(0xFF162434)
    val BgInput = Color(0xFF111924)
    val Border = Color(0xFF28384C)
    val TextPrimary = Color(0xFFE8EFF8)
    val TextSecondary = Color(0xFF95AAC2)
    val Accent = Color(0xFF38BDF8)
    val PrimaryBtn = Color(0xFF2672A8)
    val Green = Color(0xFF22C55E)
    val Amber = Color(0xFFF59E0B)
    val Red = Color(0xFFEF4444)
    val Teal = Color(0xFF2DD4BF)
}

private val DarkPalette = darkColorScheme(
    primary = DeckColors.Accent,
    onPrimary = Color(0xFF0A1420),
    secondary = DeckColors.Teal,
    background = DeckColors.BgRoot,
    surface = DeckColors.BgCard,
    onBackground = DeckColors.TextPrimary,
    onSurface = DeckColors.TextPrimary,
    outline = DeckColors.Border,
)

@Composable
fun DeckImporterTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = DarkPalette,
        content = content,
    )
}

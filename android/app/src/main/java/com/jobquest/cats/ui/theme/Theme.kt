package com.jobquest.cats.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/** The laptop dashboard's tokens, from jobquest/static/app.css, so both front-ends match. */
object Jq {
    val bg = Color(0xFF0F1218)
    val panel = Color(0xFF161B24)
    val panel2 = Color(0xFF1D232E)
    val line = Color(0xFF262E3B)
    val text = Color(0xFFE6EAF2)
    val muted = Color(0xFF8B96A8)
    val accent = Color(0xFF4F8FF7)
    val good = Color(0xFF3FBF7F)
    val warn = Color(0xFFF5A524)
    val bad = Color(0xFFEF4D64)
    val other = Color(0xFF39424F)
    val neutral = Color(0xFF5B6472)
    val radius = 12.dp
}

/** Bar colour by completion, same thresholds as the web progress bars. */
fun pctColor(pct: Double): Color = when {
    pct >= 100 -> Jq.good
    pct >= 50 -> Jq.warn
    else -> Jq.bad
}

fun parseHex(hex: String?, fallback: Color = Jq.neutral): Color =
    runCatching { Color(android.graphics.Color.parseColor(hex)) }.getOrDefault(fallback)

val MonoStyle = TextStyle(fontFamily = FontFamily.Monospace, fontSize = 13.sp)

private val base = Typography()

@Composable
fun JobQuestTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = darkColorScheme(
            background = Jq.bg,
            surface = Jq.panel,
            surfaceVariant = Jq.panel2,
            surfaceContainer = Jq.panel,
            surfaceContainerHigh = Jq.panel2,
            primary = Jq.accent,
            onPrimary = Color.White,
            secondary = Jq.good,
            onBackground = Jq.text,
            onSurface = Jq.text,
            onSurfaceVariant = Jq.muted,
            outline = Jq.line,
            outlineVariant = Jq.line,
            error = Jq.bad,
        ),
        typography = base.copy(
            headlineSmall = base.headlineSmall.copy(fontWeight = FontWeight.SemiBold),
            titleMedium = base.titleMedium.copy(fontWeight = FontWeight.SemiBold),
        ),
        content = content,
    )
}

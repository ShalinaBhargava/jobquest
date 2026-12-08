package com.jobquest.cats.ui.components

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.jobquest.cats.container
import com.jobquest.cats.net.Remote
import com.jobquest.cats.ui.theme.Jq
import com.jobquest.cats.ui.theme.MonoStyle
import com.jobquest.cats.ui.theme.pctColor
import kotlinx.serialization.KSerializer
import java.util.Locale
import kotlin.math.abs
import kotlin.math.max

// ---- formatting ------------------------------------------------------------------------

fun hours(h: Double): String =
    if (abs(h) >= 10) String.format(Locale.US, "%.0fh", h) else String.format(Locale.US, "%.1fh", h)

fun signedHours(h: Double): String = (if (h >= 0) "+" else "−") + hours(abs(h))

fun ageLabel(ms: Long): String {
    val minutes = (System.currentTimeMillis() - ms) / 60_000
    return when {
        minutes < 1 -> "just now"
        minutes < 60 -> "${minutes}m ago"
        minutes < 1440 -> "${minutes / 60}h ago"
        else -> "${minutes / 1440}d ago"
    }
}

/** "2026-09-14T09:05:00" -> "09:05". */
fun clock(ts: String?): String = ts?.takeIf { it.length >= 16 }?.substring(11, 16) ?: "—"

/** The laptop's markdown, flattened to readable plain text. */
fun plainMarkdown(md: String): String = md.lines().joinToString("\n") { line ->
    line.replace(Regex("^#{1,6}\\s*"), "")
        .replace("**", "")
        .replace(Regex("^\\s*[-*]\\s+"), "• ")
}

fun <T> Remote<T>.dataOrNull(): T? = (this as? Remote.Ready<T>)?.data

// ---- data loading ----------------------------------------------------------------------

/** Cache-first load of one laptop endpoint; bump [refresh] to fetch again. */
@Composable
fun <T> rememberRemote(path: String, serializer: KSerializer<T>, refresh: Int): Remote<T> {
    val repo = LocalContext.current.container.hunt
    val state by produceState<Remote<T>>(Remote.Loading, path, refresh) {
        repo.stream(path, serializer).collect { value = it }
    }
    return state
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun RefreshList(refreshing: Boolean, onRefresh: () -> Unit, content: LazyListScope.() -> Unit) {
    PullToRefreshBox(isRefreshing = refreshing, onRefresh = onRefresh, modifier = Modifier.fillMaxSize()) {
        LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
            content = content,
        )
    }
}

/**
 * Renders a loaded value. [quiet] blocks stay invisible while loading or failed, so one
 * screen with several endpoints shows a single error rather than one per section.
 */
@Composable
fun <T> RemoteBlock(
    state: Remote<T>,
    onRetry: () -> Unit,
    quiet: Boolean = false,
    content: @Composable (T) -> Unit,
) {
    when (state) {
        is Remote.Loading -> if (!quiet) {
            Box(Modifier.fillMaxWidth().padding(24.dp), contentAlignment = Alignment.Center) {
                CircularProgressIndicator()
            }
        }
        is Remote.Failed -> if (!quiet) {
            Panel {
                Text(state.error, color = Jq.bad)
                TextButton(onClick = onRetry) { Text("Retry") }
            }
        }
        is Remote.Ready -> Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
            if (!quiet && state.error != null) OfflineBanner(state.fetchedAtMs, state.error)
            content(state.data)
        }
    }
}

// ---- building blocks -------------------------------------------------------------------

@Composable
fun OfflineBanner(fetchedAtMs: Long, error: String) {
    Text(
        "$error · showing data from ${ageLabel(fetchedAtMs)}",
        color = Jq.warn,
        style = MaterialTheme.typography.bodySmall,
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(Jq.radius))
            .background(Jq.warn.copy(alpha = 0.12f))
            .padding(horizontal = 12.dp, vertical = 8.dp),
    )
}

@Composable
fun Panel(
    modifier: Modifier = Modifier,
    title: String? = null,
    trailing: (@Composable () -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    val shape = RoundedCornerShape(Jq.radius)
    Column(
        modifier
            .fillMaxWidth()
            .clip(shape)
            .background(Jq.panel)
            .border(1.dp, Jq.line, shape)
            .padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        if (title != null || trailing != null) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Text(title.orEmpty(), style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f))
                trailing?.invoke()
            }
        }
        content()
    }
}

@Composable
fun StatCard(label: String, value: String, sub: String, pct: Double?, modifier: Modifier = Modifier) {
    Panel(modifier) {
        Text(label.uppercase(Locale.US), style = MaterialTheme.typography.labelSmall, color = Jq.muted)
        Text(value, style = MaterialTheme.typography.headlineSmall)
        Text(sub, style = MaterialTheme.typography.bodySmall, color = Jq.muted, maxLines = 2)
        if (pct != null) ProgressBar(pct)
    }
}

/** Two-column grid of stat cards. */
@Composable
fun StatGrid(cards: List<@Composable (Modifier) -> Unit>) {
    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        cards.chunked(2).forEach { row ->
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                row.forEach { it(Modifier.weight(1f)) }
                if (row.size == 1) Box(Modifier.weight(1f))
            }
        }
    }
}

@Composable
fun ProgressBar(pct: Double, modifier: Modifier = Modifier, color: Color = pctColor(pct)) {
    Box(
        modifier
            .fillMaxWidth()
            .height(6.dp)
            .clip(RoundedCornerShape(3.dp))
            .background(Jq.line)
    ) {
        Box(
            Modifier
                .fillMaxWidth((pct / 100).coerceIn(0.0, 1.0).toFloat())
                .fillMaxHeight()
                .background(color)
        )
    }
}

@Composable
fun ProgressRing(pct: Double, label: String, diameter: Dp = 68.dp) {
    Box(Modifier.size(diameter), contentAlignment = Alignment.Center) {
        Canvas(Modifier.fillMaxSize()) {
            val stroke = 7.dp.toPx()
            val inset = Offset(stroke / 2, stroke / 2)
            val arcSize = Size(size.width - stroke, size.height - stroke)
            drawArc(Jq.line, 0f, 360f, false, topLeft = inset, size = arcSize, style = Stroke(stroke))
            drawArc(
                pctColor(pct), -90f, (pct / 100).coerceIn(0.0, 1.0).toFloat() * 360f, false,
                topLeft = inset, size = arcSize, style = Stroke(stroke, cap = StrokeCap.Round),
            )
        }
        Text(label, style = MaterialTheme.typography.labelLarge)
    }
}

@Composable
fun Chip(text: String, color: Color) {
    Text(
        text,
        color = color,
        style = MaterialTheme.typography.labelSmall,
        maxLines = 1,
        modifier = Modifier
            .clip(RoundedCornerShape(50))
            .background(color.copy(alpha = 0.13f))
            .padding(horizontal = 8.dp, vertical = 2.dp),
    )
}

data class BarDatum(val label: String, val primary: Double, val total: Double = primary)

/** Vertical bars; the grey part is [BarDatum.total], the coloured part [BarDatum.primary]. */
@Composable
fun StackedBars(data: List<BarDatum>, color: Color = Jq.good, height: Dp = 110.dp) {
    val top = max(data.maxOfOrNull { max(it.total, it.primary) } ?: 0.0, 0.1)
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Canvas(Modifier.fillMaxWidth().height(height)) {
            val slot = size.width / data.size.coerceAtLeast(1)
            val barWidth = slot * 0.62f
            val radius = CornerRadius(3.dp.toPx())
            data.forEachIndexed { i, d ->
                val x = i * slot + (slot - barWidth) / 2
                val totalH = (d.total / top).toFloat() * size.height
                val primaryH = (d.primary / top).toFloat() * size.height
                if (totalH > 0) drawRoundRect(Jq.other, Offset(x, size.height - totalH), Size(barWidth, totalH), radius)
                if (primaryH > 0) drawRoundRect(color, Offset(x, size.height - primaryH), Size(barWidth, primaryH), radius)
            }
        }
        Row(Modifier.fillMaxWidth()) {
            data.forEach {
                Text(
                    it.label,
                    modifier = Modifier.weight(1f),
                    style = MaterialTheme.typography.labelSmall,
                    color = Jq.muted,
                    textAlign = TextAlign.Center,
                    maxLines = 1,
                    overflow = TextOverflow.Clip,
                )
            }
        }
    }
}

@Composable
fun HBarRow(label: String, value: String, fraction: Double, color: Color) {
    Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                label,
                style = MaterialTheme.typography.bodyMedium,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
            Text(value, style = MonoStyle, color = Jq.muted)
        }
        ProgressBar(fraction * 100, color = color)
    }
}

@Composable
fun Muted(text: String) {
    Text(text, style = MaterialTheme.typography.bodySmall, color = Jq.muted)
}

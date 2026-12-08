package com.jobquest.cats.ui.hunt

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp
import com.jobquest.cats.net.EpicOverview
import com.jobquest.cats.net.EpicsResponse
import com.jobquest.cats.net.Remote
import com.jobquest.cats.net.WeekPoint
import com.jobquest.cats.ui.components.BarDatum
import com.jobquest.cats.ui.components.Chip
import com.jobquest.cats.ui.components.HBarRow
import com.jobquest.cats.ui.components.Muted
import com.jobquest.cats.ui.components.Panel
import com.jobquest.cats.ui.components.ProgressBar
import com.jobquest.cats.ui.components.RefreshList
import com.jobquest.cats.ui.components.RemoteBlock
import com.jobquest.cats.ui.components.StackedBars
import com.jobquest.cats.ui.components.StatCard
import com.jobquest.cats.ui.components.StatGrid
import com.jobquest.cats.ui.components.dataOrNull
import com.jobquest.cats.ui.components.hours
import com.jobquest.cats.ui.components.rememberRemote
import com.jobquest.cats.ui.theme.Jq
import java.util.Locale

private val RANGES = listOf(8, 13, 26, 52)

// Funnel colours from epic.html, so both dashboards read the same.
private val STAGE_COLORS = mapOf(
    "applied" to Color(0xFF4F8FF7),
    "screening" to Color(0xFF22B8CF),
    "interview" to Color(0xFFF5A524),
    "offer" to Color(0xFF3FBF7F),
)

@Composable
fun EpicTab() {
    var tick by remember { mutableIntStateOf(0) }
    var weeks by rememberSaveable { mutableIntStateOf(13) }
    val overview = rememberRemote("/api/epic/overview?weeks=$weeks", EpicOverview.serializer(), tick)
    val epics = rememberRemote("/api/epics", EpicsResponse.serializer(), tick)

    RefreshList(refreshing = overview is Remote.Loading, onRefresh = { tick++ }) {
        item {
            RemoteBlock(overview, onRetry = { tick++ }) { o ->
                EpicHeader(o.epic, null)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    RANGES.forEach { w ->
                        FilterChip(selected = weeks == w, onClick = { weeks = w }, label = { Text("${w}w") })
                    }
                }
                Totals(o)
                TrendPanel("Productive hours", o.series, Jq.good) { it.hours }
                TrendPanel("Stories done", o.series, Jq.accent) { it.storiesDone.toDouble() }
                TrendPanel("Applications", o.series, Color(0xFF8B7CF6)) { it.applications.toDouble() }
                TrendPanel("Interviews", o.series, Jq.warn) { it.interviews.toDouble() }
                FunnelPanel(o)
            }
        }
        item {
            RemoteBlock(epics, onRetry = { tick++ }, quiet = true) { data ->
                if (data.epics.size > 1) Panel(title = "All epics") {
                    data.epics.forEach { e ->
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Chip(e.status, if (e.status == "active") Jq.good else Jq.muted)
                            if (e.id == data.focus?.id) Chip("in focus", Jq.accent)
                        }
                        Text(e.title)
                        ProgressBar(e.pct)
                    }
                }
            }
        }
    }
}

@Composable
private fun Totals(o: EpicOverview) {
    val t = o.totals
    StatGrid(
        listOf(
            { m -> StatCard("Hours invested", hours(t.hours), "${hours(o.avgHoursPerWeek)} per active week", null, m) },
            { m ->
                StatCard("Applications", "${t.applications}",
                    String.format(Locale.US, "%.0f%% replied", o.funnel.responseRate), null, m)
            },
            { m ->
                StatCard("Interviews", "${t.interviews}",
                    o.hoursPerInterview?.let { "${hours(it)} of work each" } ?: "none yet", null, m)
            },
            { m -> StatCard("Stories done", "${t.storiesDone}", "in ${o.series.size} weeks", null, m) },
        )
    )
}

@Composable
private fun TrendPanel(title: String, series: List<WeekPoint>, color: Color, value: (WeekPoint) -> Double) {
    // Label roughly every fourth week so 26/52-week ranges stay legible.
    val every = (series.size / 6).coerceAtLeast(1)
    Panel(title = title) {
        StackedBars(
            series.mapIndexed { i, w ->
                BarDatum(if (i % every == 0 || w.isCurrent) w.label else "", value(w))
            },
            color = color,
            height = 90.dp,
        )
    }
}

@Composable
private fun FunnelPanel(o: EpicOverview) {
    val f = o.funnel
    val top = (f.reached["applied"] ?: f.total).coerceAtLeast(1)
    Panel(title = "Funnel") {
        listOf("applied", "screening", "interview", "offer").forEach { stage ->
            val n = f.reached[stage] ?: 0
            HBarRow(stage, "$n", n.toDouble() / top, STAGE_COLORS.getValue(stage))
        }
        Muted("${f.rejected} rejected · ${f.ghosted} ghosted · ${f.interviewsScheduled} interviews scheduled")
    }
}

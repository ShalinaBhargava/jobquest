package com.jobquest.cats.ui.hunt

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.jobquest.cats.container
import com.jobquest.cats.net.Alert
import com.jobquest.cats.net.AlertsResponse
import com.jobquest.cats.net.Board
import com.jobquest.cats.net.Categories
import com.jobquest.cats.net.DaySummary
import com.jobquest.cats.net.Epic
import com.jobquest.cats.net.Interview
import com.jobquest.cats.net.InterviewsResponse
import com.jobquest.cats.net.Remote
import com.jobquest.cats.net.ReportResponse
import com.jobquest.cats.net.StreakResponse
import com.jobquest.cats.net.TopItem
import com.jobquest.cats.net.WeekSummary
import com.jobquest.cats.ui.components.BarDatum
import com.jobquest.cats.ui.components.Chip
import com.jobquest.cats.ui.components.HBarRow
import com.jobquest.cats.ui.components.Muted
import com.jobquest.cats.ui.components.Panel
import com.jobquest.cats.ui.components.ProgressRing
import com.jobquest.cats.ui.components.RefreshList
import com.jobquest.cats.ui.components.RemoteBlock
import com.jobquest.cats.ui.components.StackedBars
import com.jobquest.cats.ui.components.StatCard
import com.jobquest.cats.ui.components.StatGrid
import com.jobquest.cats.ui.components.clock
import com.jobquest.cats.ui.components.dataOrNull
import com.jobquest.cats.ui.components.hours
import com.jobquest.cats.ui.components.plainMarkdown
import com.jobquest.cats.ui.components.rememberRemote
import com.jobquest.cats.ui.components.signedHours
import com.jobquest.cats.ui.theme.Jq
import com.jobquest.cats.ui.theme.parseHex
import kotlinx.coroutines.launch
import java.time.LocalDate
import java.time.format.TextStyle
import java.util.Locale

@Composable
fun TodayTab() {
    var tick by remember { mutableIntStateOf(0) }
    val sync = LocalContext.current.container.sync
    val scope = rememberCoroutineScope()

    val board = rememberRemote("/api/board", Board.serializer(), tick)
    val today = rememberRemote("/api/summary/today", DaySummary.serializer(), tick)
    val streak = rememberRemote("/api/streak", StreakResponse.serializer(), tick)
    val interviews = rememberRemote("/api/interviews?days=14", InterviewsResponse.serializer(), tick)
    val alerts = rememberRemote("/api/alerts?limit=8", AlertsResponse.serializer(), tick)
    val report = rememberRemote("/api/reports/latest", ReportResponse.serializer(), tick)
    val colors = rememberRemote("/api/categories", Categories.serializer(), tick).dataOrNull()?.colors.orEmpty()

    RefreshList(refreshing = board is Remote.Loading, onRefresh = { tick++ }) {
        item {
            RemoteBlock(board, onRetry = { tick++ }) { b ->
                EpicHeader(b.epic, streak.dataOrNull()?.days)
                StatCards(today.dataOrNull(), b.summary)
            }
        }
        item {
            RemoteBlock(interviews, onRetry = { tick++ }, quiet = true) { data ->
                if (data.upcoming.isNotEmpty()) InterviewsPanel(data.upcoming.take(6))
            }
        }
        item {
            RemoteBlock(alerts, onRetry = { tick++ }, quiet = true) { data ->
                if (data.alerts.isNotEmpty()) AlertsPanel(data.alerts) { alert ->
                    scope.launch {
                        sync.send("ALERT_RESOLVE", "alert:${alert.id}", "/api/alerts/${alert.id}/resolve")
                        tick++
                    }
                }
            }
        }
        item {
            RemoteBlock(board, onRetry = { tick++ }, quiet = true) { b ->
                WeekHoursPanel(b.summary)
                WhereTheWeekWent(b.summary, colors)
            }
        }
        item {
            RemoteBlock(report, onRetry = { tick++ }, quiet = true) { data ->
                data.report?.let {
                    Panel(title = "Agent notes") {
                        Muted("${it.kind} · ${it.engine} · ${clock(it.createdAt)}")
                        Text(plainMarkdown(it.bodyMd), style = MaterialTheme.typography.bodyMedium)
                    }
                }
            }
        }
        item {
            RemoteBlock(today, onRetry = { tick++ }, quiet = true) { d ->
                TopList("Today's top sites", d.topDomains, colors)
                SessionPanel(d)
            }
        }
    }
}

@Composable
fun EpicHeader(epic: Epic?, streakDays: Int?) {
    if (epic == null) return
    Panel {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
            ProgressRing(epic.pct, "${epic.pct.toInt()}%")
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Muted(epic.key)
                Text(epic.title, style = MaterialTheme.typography.titleMedium)
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Chip("${epic.storiesDone}/${epic.storiesTotal} stories", Jq.accent)
                    epic.daysLeft?.let { Chip("${it}d left", if (it < 14) Jq.bad else Jq.muted) }
                    streakDays?.let { if (it > 0) Chip("🔥 $it", Jq.warn) }
                }
            }
        }
    }
}

@Composable
private fun StatCards(day: DaySummary?, week: WeekSummary) {
    StatGrid(
        listOf(
            { m ->
                StatCard(
                    "Today",
                    day?.let { hours(it.loggedHours) } ?: "—",
                    day?.let { "of ${hours(it.dailyTarget)} · ${it.pct.toInt()}%" } ?: "",
                    day?.pct, m,
                )
            },
            { m ->
                StatCard(
                    "This week", hours(week.loggedHours),
                    "of ${hours(week.targetHours)} · ${week.hoursPct.toInt()}%", week.hoursPct, m,
                )
            },
            { m ->
                StatCard(
                    "Pace", signedHours(week.paceDelta),
                    "${week.elapsedPct.toInt()}% of week gone", null, m,
                )
            },
            { m ->
                StatCard(
                    "Stories", "${week.storiesDone}/${week.storiesTotal}",
                    when {
                        week.overdue.isNotEmpty() -> "${week.overdue.size} overdue"
                        week.atRisk.isNotEmpty() -> "${week.atRisk.size} due soon"
                        else -> "nothing overdue"
                    },
                    null, m,
                )
            },
        )
    )
}

@Composable
fun InterviewsPanel(list: List<Interview>) {
    Panel(title = "Interviews coming up") {
        list.forEach { iv ->
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Chip(
                    when (iv.daysAway) {
                        0 -> "today"; 1 -> "tomorrow"; null -> "—"; else -> "${iv.daysAway}d"
                    },
                    if ((iv.daysAway ?: 99) <= 1) Jq.warn else Jq.accent,
                )
                Column(Modifier.weight(1f)) {
                    Text(iv.company, style = MaterialTheme.typography.bodyLarge)
                    Muted(listOfNotNull(iv.whenLabel, iv.role?.takeIf { it.isNotBlank() }).joinToString(" · "))
                }
            }
        }
    }
}

@Composable
fun AlertsPanel(alerts: List<Alert>, onDismiss: (Alert) -> Unit) {
    Panel(title = "Needs your attention") {
        alerts.forEach { a ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Chip(a.level, levelColor(a.level))
                    Text(a.message, style = MaterialTheme.typography.bodyMedium)
                }
                TextButton(onClick = { onDismiss(a) }) { Text("Dismiss") }
            }
        }
    }
}

fun levelColor(level: String) = when (level) {
    "critical" -> Jq.bad
    "warn" -> Jq.warn
    else -> Jq.accent
}

@Composable
private fun WeekHoursPanel(week: WeekSummary) {
    Panel(title = "Hours this week") {
        val days = week.daily.toSortedMap().map { (date, h) ->
            val label = runCatching {
                LocalDate.parse(date).dayOfWeek.getDisplayName(TextStyle.SHORT, Locale.getDefault())
            }.getOrDefault(date.takeLast(2))
            BarDatum(label, h.productive, h.total)
        }
        StackedBars(days)
        Muted("green = counted toward your goal, grey = everything else tracked")
    }
}

@Composable
private fun WhereTheWeekWent(week: WeekSummary, colors: Map<String, String>) {
    // Categories that round to 0.0h are noise, not information.
    val shown = week.byCategory.filterValues { it.hours >= 0.05 }
    if (shown.isEmpty()) return
    val top = shown.values.maxOf { it.hours }.coerceAtLeast(0.1)
    Panel(title = "Where the week went") {
        shown.forEach { (cat, h) ->
            HBarRow(cat, hours(h.hours), h.hours / top, parseHex(colors[cat]))
        }
    }
}

@Composable
fun TopList(title: String, items: List<TopItem>, colors: Map<String, String>) {
    if (items.isEmpty()) return
    val top = items.maxOf { it.hours }.coerceAtLeast(0.01)
    Panel(title = title) {
        items.forEach { HBarRow(it.key, hours(it.hours), it.hours / top, parseHex(colors[it.category])) }
    }
}

@Composable
private fun SessionPanel(d: DaySummary) {
    Panel(title = "Session") {
        Row(Modifier.fillMaxWidth()) {
            Column(Modifier.weight(1f)) { Muted("First login"); Text(clock(d.firstLogin)) }
            Column(Modifier.weight(1f)) { Muted("Last activity"); Text(clock(d.lastLogout)) }
        }
        Row(Modifier.fillMaxWidth()) {
            Column(Modifier.weight(1f)) { Muted("Tracked today"); Text(hours(d.totalTrackedHours)) }
            Column(Modifier.weight(1f)) { Muted("Off-goal"); Text(hours(d.distractionHours)) }
        }
    }
}

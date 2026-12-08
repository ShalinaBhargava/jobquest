package com.jobquest.cats.ui.hunt

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.unit.dp
import com.jobquest.cats.net.Categories
import com.jobquest.cats.net.DeviceSummary
import com.jobquest.cats.net.FocusSessionsResponse
import com.jobquest.cats.ui.components.Chip
import com.jobquest.cats.ui.theme.Jq
import com.jobquest.cats.net.Remote
import com.jobquest.cats.ui.components.BarDatum
import com.jobquest.cats.ui.components.HBarRow
import com.jobquest.cats.ui.components.Muted
import com.jobquest.cats.ui.components.Panel
import com.jobquest.cats.ui.components.RefreshList
import com.jobquest.cats.ui.components.RemoteBlock
import com.jobquest.cats.ui.components.StackedBars
import com.jobquest.cats.ui.components.StatCard
import com.jobquest.cats.ui.components.StatGrid
import com.jobquest.cats.ui.components.clock
import com.jobquest.cats.ui.components.dataOrNull
import com.jobquest.cats.ui.components.hours
import com.jobquest.cats.ui.components.rememberRemote
import com.jobquest.cats.ui.theme.parseHex

@Composable
fun DevicesTab() {
    var tick by remember { mutableIntStateOf(0) }
    var device by rememberSaveable { mutableStateOf("laptop") }
    var days by rememberSaveable { mutableIntStateOf(7) }
    val summary = rememberRemote("/api/device/$device?days=$days", DeviceSummary.serializer(), tick)
    val colors = rememberRemote("/api/categories", Categories.serializer(), tick).dataOrNull()?.colors.orEmpty()
    val focus = rememberRemote("/api/focus/sessions?days=$days", FocusSessionsResponse.serializer(), tick)

    RefreshList(refreshing = summary is Remote.Loading, onRefresh = { tick++ }) {
        item {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                listOf("laptop" to "Laptop", "phone" to "Phone").forEach { (key, label) ->
                    FilterChip(selected = device == key, onClick = { device = key }, label = { Text(label) })
                }
                listOf(1, 7, 30).forEach { d ->
                    FilterChip(selected = days == d, onClick = { days = d }, label = { Text("${d}d") })
                }
            }
        }
        item {
            RemoteBlock(summary, onRetry = { tick++ }) { s ->
                if (!s.hasData) {
                    Panel { Muted("No ${s.device} activity between ${s.start} and ${s.end}.") }
                    return@RemoteBlock
                }
                StatGrid(
                    listOf(
                        { m -> StatCard("Tracked", hours(s.hours.total), "${s.start} → ${s.end}", null, m) },
                        { m ->
                            StatCard("Productive", hours(s.hours.productive),
                                "${s.hours.productivePct.toInt()}% of tracked", s.hours.productivePct, m)
                        },
                        { m -> StatCard("Active", hours(s.engagement.activeHours), "input happening", null, m) },
                        { m -> StatCard("Last seen", clock(s.lastSeen), s.lastSeen?.take(10) ?: "", null, m) },
                    )
                )
                if (s.daily.size > 1) Panel(title = "Day by day") {
                    StackedBars(s.daily.map { BarDatum(it.date.takeLast(2), it.productive, it.total) })
                }
                val topCat = s.categories.maxOfOrNull { it.hours }?.coerceAtLeast(0.01) ?: 1.0
                Panel(title = "Categories") {
                    s.categories.forEach {
                        HBarRow(it.label.ifBlank { it.category }, hours(it.hours), it.hours / topCat,
                            parseHex(colors[it.category]))
                    }
                }
                TopList(if (device == "phone") "Apps" else "Apps & sites", s.apps, colors)
            }
        }
        if (device == "phone") {
            item {
                RemoteBlock(focus, onRetry = { tick++ }, quiet = true) { f ->
                    Panel(title = "Focus sessions") {
                        Muted("${f.totals.completed} of ${f.totals.count} finished · ${hours(f.totals.focusedHours)} focused")
                        f.sessions.take(8).forEach { session ->
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                Chip(
                                    if (session.completed == 1) "done" else "gave up",
                                    if (session.completed == 1) Jq.good else Jq.muted,
                                )
                                Text("${session.startedAt.take(10)} ${clock(session.startedAt)}")
                                Muted("${session.focusedMinutes.toInt()}/${session.plannedMinutes.toInt()} min · ${session.blockedAttempts} blocked")
                            }
                        }
                        if (f.sessions.isEmpty()) Muted("No focus sessions synced for this range yet.")
                    }
                }
            }
        }
    }
}

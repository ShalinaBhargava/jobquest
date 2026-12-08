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
import com.jobquest.cats.net.ActivityResponse
import com.jobquest.cats.net.Categories
import com.jobquest.cats.net.Remote
import com.jobquest.cats.ui.components.Chip
import com.jobquest.cats.ui.components.HBarRow
import com.jobquest.cats.ui.components.Muted
import com.jobquest.cats.ui.components.Panel
import com.jobquest.cats.ui.components.RefreshList
import com.jobquest.cats.ui.components.RemoteBlock
import com.jobquest.cats.ui.components.StatCard
import com.jobquest.cats.ui.components.StatGrid
import com.jobquest.cats.ui.components.clock
import com.jobquest.cats.ui.components.dataOrNull
import com.jobquest.cats.ui.components.hours
import com.jobquest.cats.ui.components.rememberRemote
import com.jobquest.cats.ui.theme.parseHex

/** The laptop's Activity page: active vs passive time, sites visited, and the lock/login log. */
@Composable
fun ActivityTab() {
    var tick by remember { mutableIntStateOf(0) }
    var days by rememberSaveable { mutableIntStateOf(7) }
    val activity = rememberRemote("/api/activity?days=$days", ActivityResponse.serializer(), tick)
    val colors = rememberRemote("/api/categories", Categories.serializer(), tick).dataOrNull()?.colors.orEmpty()

    RefreshList(refreshing = activity is Remote.Loading, onRefresh = { tick++ }) {
        item {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                listOf(1, 7, 14, 30).forEach { d ->
                    FilterChip(selected = days == d, onClick = { days = d }, label = { Text("${d}d") })
                }
            }
        }
        item {
            RemoteBlock(activity, onRetry = { tick++ }) { a ->
                val e = a.engagement
                StatGrid(
                    listOf(
                        { m -> StatCard("Active", hours(e.activeHours), "input happening", null, m) },
                        { m -> StatCard("Passive", hours(e.passiveHours), "focused, no input", null, m) },
                    )
                )
                Panel(title = "Sites") {
                    Muted("${a.start} → ${a.end}")
                    if (a.sites.isEmpty()) Muted("No sites recorded in this range.")
                    val top = a.sites.maxOfOrNull { it.hours }?.coerceAtLeast(0.01) ?: 1.0
                    a.sites.take(15).forEach { s ->
                        HBarRow(s.domain, "${hours(s.hours)} · ${s.visits}×", s.hours / top, parseHex(colors[s.category]))
                    }
                }
                Panel(title = "Login / lock log") {
                    if (a.sessions.isEmpty()) Muted("Nothing logged in this range.")
                    a.sessions.take(12).forEach { ev ->
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Chip(ev.kind, com.jobquest.cats.ui.theme.Jq.muted)
                            Text("${ev.at.take(10)} ${clock(ev.at)}")
                            Muted(ev.device)
                        }
                    }
                }
            }
        }
    }
}

package com.jobquest.cats.ui.hunt

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.jobquest.cats.net.Application
import com.jobquest.cats.net.ApplicationsResponse
import com.jobquest.cats.net.InterviewsResponse
import com.jobquest.cats.net.Remote
import com.jobquest.cats.ui.components.Chip
import com.jobquest.cats.ui.components.Muted
import com.jobquest.cats.ui.components.Panel
import com.jobquest.cats.ui.components.RefreshList
import com.jobquest.cats.ui.components.RemoteBlock
import com.jobquest.cats.ui.components.rememberRemote
import com.jobquest.cats.ui.theme.Jq

@Composable
fun PipelineTab() {
    var tick by remember { mutableIntStateOf(0) }
    var showClosed by rememberSaveable { mutableStateOf(false) }
    val interviews = rememberRemote("/api/interviews?days=30", InterviewsResponse.serializer(), tick)
    val apps = rememberRemote("/api/applications", ApplicationsResponse.serializer(), tick)

    RefreshList(refreshing = apps is Remote.Loading, onRefresh = { tick++ }) {
        item {
            RemoteBlock(interviews, onRetry = { tick++ }) { data ->
                if (data.upcoming.isEmpty()) {
                    Panel(title = "Interviews coming up") { Muted("Nothing scheduled in the next 30 days.") }
                } else {
                    InterviewsPanel(data.upcoming)
                }
                if (data.undated.isNotEmpty()) Panel(title = "Needs a time") {
                    data.undated.forEach { Text("${it.company} · ${it.kind ?: "interview"}") }
                    Muted("Set the time on the laptop's Epic page.")
                }
                if (data.past.isNotEmpty()) Panel(title = "Past interviews") {
                    data.past.take(8).forEach {
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Chip(it.status, if (it.status == "done") Jq.good else Jq.muted)
                            Text(it.company)
                            Muted(it.scheduledAt?.take(10) ?: "")
                        }
                    }
                }
            }
        }
        item {
            RemoteBlock(apps, onRetry = { tick++ }, quiet = true) { data ->
                val closed = setOf("rejected", "ghosted")
                val shown = data.applications.filter { showClosed || it.status !in closed }
                Panel(
                    title = "Applications (${shown.size})",
                    trailing = {
                        TextButton(onClick = { showClosed = !showClosed }) {
                            Text(if (showClosed) "Hide closed" else "Show closed")
                        }
                    },
                ) {
                    if (shown.isEmpty()) Muted("No applications yet.")
                    shown.forEach { ApplicationRow(it) }
                }
            }
        }
    }
}

@Composable
private fun ApplicationRow(app: Application) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Column(Modifier.weight(1f)) {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(app.company, style = MaterialTheme.typography.bodyLarge)
                if (app.stale) Chip("gone quiet", Jq.warn)
            }
            Muted(listOfNotNull(app.role.takeIf { it.isNotBlank() }, app.daysQuiet?.let { "${it}d quiet" })
                .joinToString(" · "))
        }
        Chip(app.status, applicationColor(app.status))
    }
}

private fun applicationColor(status: String) = when (status) {
    "offer" -> Jq.good
    "interview" -> Jq.warn
    "screening" -> Color22b8cf
    "rejected", "ghosted" -> Jq.muted
    else -> Jq.accent
}

private val Color22b8cf = androidx.compose.ui.graphics.Color(0xFF22B8CF)

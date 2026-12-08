package com.jobquest.cats.ui.hunt

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.horizontalScroll
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.unit.dp
import com.jobquest.cats.container
import com.jobquest.cats.net.JobPosting
import com.jobquest.cats.net.RadarResponse
import com.jobquest.cats.net.Remote
import com.jobquest.cats.ui.components.Chip
import com.jobquest.cats.ui.components.Muted
import com.jobquest.cats.ui.components.Panel
import com.jobquest.cats.ui.components.RefreshList
import com.jobquest.cats.ui.components.RemoteBlock
import com.jobquest.cats.ui.components.ageLabel
import com.jobquest.cats.ui.components.rememberRemote
import com.jobquest.cats.ui.theme.Jq
import kotlinx.coroutines.launch

private val FILTERS = listOf("all", "new", "seen", "applied", "dismissed")
private val ACTIONS = listOf("seen", "applied", "dismissed")

/** The laptop's Radar page: openings the job radar found, scored against what you want. */
@Composable
fun RadarTab() {
    var tick by remember { mutableIntStateOf(0) }
    var filter by rememberSaveable { mutableStateOf("all") }
    val client = LocalContext.current.container.client
    val scope = rememberCoroutineScope()
    val query = if (filter == "all") "/api/radar?limit=100" else "/api/radar?limit=100&status=$filter"
    val radar = rememberRemote(query, RadarResponse.serializer(), tick)

    RefreshList(refreshing = radar is Remote.Loading, onRefresh = { tick++ }) {
        item {
            Row(
                Modifier.horizontalScroll(rememberScrollState()),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                FILTERS.forEach { f ->
                    FilterChip(selected = filter == f, onClick = { filter = f }, label = { Text(f) })
                }
            }
        }
        item {
            RemoteBlock(radar, onRetry = { tick++ }) { data ->
                val r = data.radar
                Panel(title = "Job radar") {
                    Muted(
                        "${r.new} new of ${r.total} seen · min fit ${"%.2f".format(r.minScore)}" +
                            (r.lastRun?.let { " · last run ${it.take(16).replace('T', ' ')}" } ?: "") +
                            if (r.enabled) "" else " · radar is switched off",
                    )
                    if (r.feeds.isNotEmpty()) Muted("Watching: " + r.feeds.joinToString(", "))
                }
                if (data.postings.isEmpty()) {
                    Panel { Muted("No postings for this filter yet.") }
                }
                data.postings.forEach { p ->
                    PostingCard(p) { status ->
                        scope.launch {
                            runCatching { client.post("/api/radar/${p.id}/status", """{"status":"$status"}""") }
                            tick++
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun PostingCard(p: JobPosting, onStatus: (String) -> Unit) {
    val uri = LocalUriHandler.current
    Panel {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(p.company, style = MaterialTheme.typography.titleSmall)
            if (p.tier != "other") Chip(p.tier, if (p.tier == "top") Jq.warn else Jq.accent)
            Chip("%.2f".format(p.score), scoreColor(p.score))
        }
        Text(p.title, style = MaterialTheme.typography.bodyMedium, color = Jq.accent)
        Muted(listOf(p.location, p.source).filter { it.isNotBlank() }.joinToString(" · "))
        if (p.reason.isNotBlank()) Muted(p.reason)
        Row(Modifier.padding(top = 2.dp), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
            if (p.url.isNotBlank()) TextButton(onClick = { uri.openUri(p.url) }) { Text("Open") }
            ACTIONS.forEach { a ->
                TextButton(onClick = { onStatus(a) }, enabled = p.status != a) { Text(a) }
            }
        }
    }
}

private fun scoreColor(score: Double) = when {
    score >= 0.8 -> Jq.good
    score >= 0.65 -> Jq.warn
    else -> Jq.muted
}

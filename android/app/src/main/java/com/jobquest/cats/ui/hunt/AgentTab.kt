package com.jobquest.cats.ui.hunt

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import com.jobquest.cats.container
import com.jobquest.cats.net.AlertsResponse
import com.jobquest.cats.net.Remote
import com.jobquest.cats.net.ReportResponse
import com.jobquest.cats.ui.components.Muted
import com.jobquest.cats.ui.components.Panel
import com.jobquest.cats.ui.components.RefreshList
import com.jobquest.cats.ui.components.RemoteBlock
import com.jobquest.cats.ui.components.plainMarkdown
import com.jobquest.cats.ui.components.rememberRemote
import kotlinx.coroutines.launch

@Composable
fun AgentTab() {
    var tick by remember { mutableIntStateOf(0) }
    val sync = LocalContext.current.container.sync
    val scope = rememberCoroutineScope()
    val alerts = rememberRemote("/api/alerts?limit=50", AlertsResponse.serializer(), tick)
    val report = rememberRemote("/api/reports/latest", ReportResponse.serializer(), tick)

    RefreshList(refreshing = alerts is Remote.Loading, onRefresh = { tick++ }) {
        item {
            RemoteBlock(alerts, onRetry = { tick++ }) { data ->
                if (data.alerts.isEmpty()) {
                    Panel(title = "Needs your attention") { Muted("No open alerts.") }
                } else {
                    AlertsPanel(data.alerts) { alert ->
                        scope.launch {
                            sync.send("ALERT_RESOLVE", "alert:${alert.id}", "/api/alerts/${alert.id}/resolve")
                            tick++
                        }
                    }
                }
            }
        }
        item {
            RemoteBlock(report, onRetry = { tick++ }, quiet = true) { data ->
                val r = data.report
                if (r == null) {
                    Panel(title = "Latest report") { Muted("The agent hasn't written a report yet.") }
                } else {
                    Panel(title = "Latest ${r.kind} report") {
                        Muted("${r.periodStart} → ${r.periodEnd} · written by ${r.engine}")
                        Text(plainMarkdown(r.bodyMd), style = MaterialTheme.typography.bodyMedium)
                    }
                }
            }
        }
    }
}

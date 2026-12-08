package com.jobquest.cats.ui.hunt

import androidx.compose.foundation.layout.Column
import androidx.compose.material3.PrimaryScrollableTabRow
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.unit.dp
import com.jobquest.cats.NavRequests
import com.jobquest.cats.ui.theme.Jq

private val TABS = listOf("Today", "Prep", "Board", "Epic", "Pipeline", "Radar", "Activity", "Agent", "Devices")

/** The laptop's dashboards, one tab per page of the web UI. */
@Composable
fun HuntScreen() {
    var tab by rememberSaveable { mutableIntStateOf(0) }
    val request by NavRequests.pending.collectAsState()
    LaunchedEffect(request) {
        if (request == NavRequests.OPEN_AGENT) {
            tab = TABS.indexOf("Agent")
            NavRequests.pending.value = null
        }
    }
    Column {
        PrimaryScrollableTabRow(selectedTabIndex = tab, edgePadding = 12.dp, containerColor = Jq.bg) {
            TABS.forEachIndexed { i, title ->
                Tab(selected = tab == i, onClick = { tab = i }, text = { Text(title) })
            }
        }
        when (tab) {
            0 -> TodayTab()
            1 -> PrepTab()
            2 -> BoardTab()
            3 -> EpicTab()
            4 -> PipelineTab()
            5 -> RadarTab()
            6 -> ActivityTab()
            7 -> AgentTab()
            else -> DevicesTab()
        }
    }
}

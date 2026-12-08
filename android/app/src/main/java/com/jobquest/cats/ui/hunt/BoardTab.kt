package com.jobquest.cats.ui.hunt

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowLeft
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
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
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import com.jobquest.cats.container
import com.jobquest.cats.net.Board
import com.jobquest.cats.net.Remote
import com.jobquest.cats.net.SendResult
import com.jobquest.cats.net.Story
import com.jobquest.cats.net.Task
import com.jobquest.cats.ui.components.Chip
import com.jobquest.cats.ui.components.Muted
import com.jobquest.cats.ui.components.Panel
import com.jobquest.cats.ui.components.ProgressBar
import com.jobquest.cats.ui.components.RefreshList
import com.jobquest.cats.ui.components.RemoteBlock
import com.jobquest.cats.ui.components.hours
import com.jobquest.cats.ui.components.rememberRemote
import com.jobquest.cats.ui.theme.Jq
import com.jobquest.cats.ui.theme.MonoStyle
import kotlinx.coroutines.launch
import java.time.LocalDate

val STATUSES = listOf("todo", "in_progress", "blocked", "done")

fun statusLabel(status: String) = when (status) {
    "todo" -> "To do"
    "in_progress" -> "In progress"
    "blocked" -> "Blocked"
    "done" -> "Done"
    else -> status
}

fun statusColor(status: String) = when (status) {
    "in_progress" -> Jq.accent
    "blocked" -> Jq.bad
    "done" -> Jq.good
    else -> Jq.muted
}

@Composable
fun BoardTab() {
    var tick by remember { mutableIntStateOf(0) }
    var week by rememberSaveable { mutableStateOf<String?>(null) }
    var filter by rememberSaveable { mutableStateOf<String?>(null) }
    var message by remember { mutableStateOf<String?>(null) }
    val sync = LocalContext.current.container.sync
    val scope = rememberCoroutineScope()

    val board = rememberRemote("/api/board" + (week?.let { "?week=$it" } ?: ""), Board.serializer(), tick)

    fun write(kind: String, key: String, path: String, body: String) = scope.launch {
        message = when (sync.send(kind, key, path, body)) {
            SendResult.Sent -> null
            is SendResult.Queued -> "Saved on the phone - it'll reach the laptop when it's reachable."
        }
        tick++
    }

    RefreshList(refreshing = board is Remote.Loading, onRefresh = { tick++ }) {
        item {
            RemoteBlock(board, onRetry = { tick++ }) { b ->
                Row(verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = { week = shiftWeek(b.weekStart, -7) }) {
                        Icon(Icons.AutoMirrored.Filled.KeyboardArrowLeft, "Previous week")
                    }
                    Column(Modifier.weight(1f), horizontalAlignment = Alignment.CenterHorizontally) {
                        Text("Sprint of ${b.weekStart}", style = MaterialTheme.typography.titleMedium)
                        Muted("${hours(b.summary.loggedHours)} of ${hours(b.summary.targetHours)} · ${b.summary.storiesDone}/${b.summary.storiesTotal} done")
                    }
                    IconButton(onClick = { week = shiftWeek(b.weekStart, 7) }) {
                        Icon(Icons.AutoMirrored.Filled.KeyboardArrowRight, "Next week")
                    }
                }
                LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    item {
                        FilterChip(selected = filter == null, onClick = { filter = null },
                            label = { Text("All ${b.stories.size}") })
                    }
                    items(STATUSES) { s ->
                        FilterChip(selected = filter == s, onClick = { filter = s },
                            label = { Text("${statusLabel(s)} ${b.stories.count { it.status == s }}") })
                    }
                }
                message?.let { Text(it, color = Jq.bad, style = MaterialTheme.typography.bodySmall) }
                val shown = b.stories.filter { filter == null || it.status == filter }
                if (shown.isEmpty()) Muted("No stories here.")
                shown.forEach { story ->
                    StoryCard(
                        story,
                        onStatus = {
                            write("STORY_STATUS", "story:${story.id}", "/api/story/${story.id}/status", """{"status":"$it"}""")
                        },
                        // Send the state wanted, not "flip": a flip sent twice would undo itself.
                        onToggleTask = { task ->
                            write("TASK", "task:${task.id}", "/api/task/${task.id}/toggle", """{"done":${task.status != "done"}}""")
                        },
                    )
                }
                if (week != null) {
                    TextButton(onClick = { week = null }) { Text("Back to this week") }
                }
            }
        }
    }
}

@Composable
private fun StoryCard(story: Story, onStatus: (String) -> Unit, onToggleTask: (Task) -> Unit) {
    var menu by remember { mutableStateOf(false) }
    Panel {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(story.key, style = MonoStyle, color = Jq.muted)
            story.category?.let { Chip(it, Jq.accent) }
            if (story.overdue) Chip("overdue", Jq.bad) else if (story.atRisk) Chip("due soon", Jq.warn)
            Box(Modifier.weight(1f))
            Box {
                TextButton(onClick = { menu = true }) {
                    Text(statusLabel(story.status), color = statusColor(story.status))
                }
                DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                    STATUSES.filter { it != story.status }.forEach { s ->
                        DropdownMenuItem(text = { Text(statusLabel(s)) }, onClick = {
                            menu = false
                            onStatus(s)
                        })
                    }
                }
            }
        }
        Text(story.title, style = MaterialTheme.typography.bodyLarge)
        Row(Modifier.fillMaxWidth()) {
            Muted("${hours(story.loggedHours)} / ${hours(story.targetHours)}")
            Box(Modifier.weight(1f))
            story.dueDate?.let { Muted("due $it") }
        }
        ProgressBar(story.pct)
        story.tasks.forEach { task ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                Checkbox(checked = task.status == "done", onCheckedChange = { onToggleTask(task) })
                Text(
                    task.title,
                    style = MaterialTheme.typography.bodyMedium,
                    textDecoration = if (task.status == "done") TextDecoration.LineThrough else null,
                    color = if (task.status == "done") Jq.muted else Jq.text,
                )
            }
        }
    }
}

private fun shiftWeek(weekStart: String, days: Long): String =
    runCatching { LocalDate.parse(weekStart).plusDays(days).toString() }.getOrDefault(weekStart)

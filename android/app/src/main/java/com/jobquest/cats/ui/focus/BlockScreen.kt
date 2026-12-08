package com.jobquest.cats.ui.focus

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.jobquest.cats.data.FocusSessionEntity
import com.jobquest.cats.focus.Mark
import com.jobquest.cats.focus.SessionEngine
import com.jobquest.cats.ui.theme.Jq
import kotlinx.coroutines.delay
import java.util.Locale

fun formatRemaining(ms: Long): String {
    val total = (ms / 1000).coerceAtLeast(0)
    val h = total / 3600
    val m = (total % 3600) / 60
    val s = total % 60
    return if (h > 0) String.format(Locale.US, "%d:%02d:%02d", h, m, s) else String.format(Locale.US, "%d:%02d", m, s)
}

@Composable
fun rememberNow(periodMs: Long = 1000): Long {
    val now by produceState(System.currentTimeMillis()) {
        while (true) {
            value = System.currentTimeMillis()
            delay(periodMs)
        }
    }
    return now
}

/** Shown over any app that isn't a job app while a session runs. */
@Composable
fun BlockScreen(
    appLabel: String,
    session: FocusSessionEntity,
    marks: List<Mark>,
    onBackToWork: () -> Unit,
    onGiveUp: () -> Unit,
) {
    val now = rememberNow()
    val live = SessionEngine.live(session.startedAtMs, session.endsAtMs, marks, now)
    var confirming by remember { mutableStateOf(false) }

    Column(
        Modifier
            .fillMaxSize()
            .background(Jq.bg)
            .padding(horizontal = 28.dp, vertical = 56.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(
            formatRemaining(live.remainingMs),
            style = MaterialTheme.typography.displayMedium,
            color = Jq.text,
        )
        Text(
            "Focus session in progress",
            style = MaterialTheme.typography.headlineSmall,
            color = Jq.text,
            textAlign = TextAlign.Center,
        )
        Text(
            "$appLabel isn't a job app, so it's closed until the session ends.",
            color = Jq.muted,
            textAlign = TextAlign.Center,
        )
        if (!confirming) {
            Button(
                onClick = onBackToWork,
                colors = ButtonDefaults.buttonColors(containerColor = Jq.accent, contentColor = Jq.bg),
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Back to work") }
            TextButton(onClick = { confirming = true }) { Text("End this session", color = Jq.muted) }
        } else {
            Text(
                "Ending now keeps the ${live.soFar.focusedSec / 60} minutes you've focused so far.",
                color = Jq.text,
                textAlign = TextAlign.Center,
            )
            Button(
                onClick = { confirming = false },
                colors = ButtonDefaults.buttonColors(containerColor = Jq.accent, contentColor = Jq.bg),
                modifier = Modifier.fillMaxWidth(),
            ) { Text("Keep going") }
            OutlinedButton(onClick = onGiveUp, modifier = Modifier.fillMaxWidth()) {
                Text("End session", color = Jq.bad)
            }
        }
    }
}

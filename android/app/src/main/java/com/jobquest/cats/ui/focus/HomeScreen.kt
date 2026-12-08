package com.jobquest.cats.ui.focus

import android.content.Intent
import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Switch
import androidx.compose.material3.SwitchDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.jobquest.cats.BuildConfig
import com.jobquest.cats.container
import com.jobquest.cats.data.FocusSessionEntity
import com.jobquest.cats.focus.BreakPlan
import com.jobquest.cats.focus.Breaks
import com.jobquest.cats.focus.FocusMath
import com.jobquest.cats.focus.FocusService
import com.jobquest.cats.focus.FocusState
import com.jobquest.cats.focus.InstalledApp
import com.jobquest.cats.focus.SessionEngine
import com.jobquest.cats.focus.breakPlan
import com.jobquest.cats.net.Board
import com.jobquest.cats.ui.components.Panel
import com.jobquest.cats.ui.components.dataOrNull
import com.jobquest.cats.ui.components.rememberRemote
import com.jobquest.cats.ui.theme.Jq
import kotlinx.coroutines.launch
import kotlin.math.roundToInt

/** The Focus tab: set up a session, watch it run, and see how it went. */
@Composable
fun HomeScreen() {
    val container = LocalContext.current.container
    val scope = rememberCoroutineScope()
    val active by container.focus.observeActive().collectAsStateWithLifecycle(initialValue = null)
    val result by container.focus.observeUnseenResult().collectAsStateWithLifecycle(initialValue = null)
    var editingApps by rememberSaveable { mutableStateOf(false) }

    // Settle a session that ran out while the app was closed.
    LaunchedEffect(Unit) { container.focus.reconcile() }

    Box(Modifier.fillMaxSize().background(Jq.bg)) {
        val session = active
        val finished = result
        when {
            editingApps -> {
                BackHandler { editingApps = false }
                AllowListScreen(onBack = { editingApps = false })
            }
            session != null -> FocusRunning(session)
            finished != null -> FocusResult(finished) { scope.launch { container.focus.markResultSeen(finished.id) } }
            else -> FocusSetup(onEditApps = { editingApps = true })
        }
    }
}

private val PRESETS = listOf(25, 50, 90, 120, 240, 360)

// Labels say what the chip does, not a length: "1 + 1 min" read as a session duration.
private val BREAK_CHOICES = listOf(
    "none" to "No breaks",
    "short" to "5-min break every 25 min",
    "long" to "10-min break every 50 min",
    "debug" to "1-min break every minute",   // debug builds only, to see a break without waiting
)

private fun breakLabel(choice: String): String? =
    BREAK_CHOICES.firstOrNull { it.first == choice && choice != "none" }?.second

private fun breakPlanFor(choice: String): BreakPlan? = when (choice) {
    "short" -> BreakPlan.SHORT
    "long" -> BreakPlan.LONG
    "debug" -> BreakPlan(1, 1)
    else -> null
}

@Composable
private fun FocusSetup(onEditApps: () -> Unit) {
    val context = LocalContext.current
    val container = context.container
    val scope = rememberCoroutineScope()
    var minutes by rememberSaveable { mutableIntStateOf(50) }
    var storyId by rememberSaveable { mutableStateOf<Int?>(null) }
    var breakChoice by rememberSaveable { mutableStateOf("none") }
    val stories = rememberRemote("/api/board", Board.serializer(), 0).dataOrNull()
        ?.stories?.filter { it.status != "done" }
    val browserAllowed by container.settings.browserAllowed.collectAsStateWithLifecycle(initialValue = true)
    val rules by container.allowList.observeRules().collectAsStateWithLifecycle(initialValue = emptyList())
    var jobAppCount by remember { mutableStateOf<Int?>(null) }
    LaunchedEffect(rules) {
        val installed = container.allowList.launcherApps().map { it.pkg }.toSet()
        jobAppCount = container.allowList.jobApps().count { it in installed }
    }
    val permissions = rememberFocusPermissions()

    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Text("Focus", style = MaterialTheme.typography.headlineSmall, color = Jq.text)
        Text(
            "Only your job apps stay open while a session runs. Everything else is covered until it ends.",
            color = Jq.muted,
        )

        Panel(title = "How long?") {
            Text(formatMinutes(minutes), style = MaterialTheme.typography.headlineMedium, color = Jq.accent)
            Slider(
                value = minutes.coerceIn(FocusMath.MIN_MINUTES, FocusMath.MAX_MINUTES).toFloat(),
                onValueChange = {
                    minutes = ((it / 5).roundToInt() * 5).coerceIn(FocusMath.MIN_MINUTES, FocusMath.MAX_MINUTES)
                },
                valueRange = FocusMath.MIN_MINUTES.toFloat()..FocusMath.MAX_MINUTES.toFloat(),
                // Snapping to 5 minutes happens in onValueChange; slider steps would draw 68 tick dots.
                colors = SliderDefaults.colors(thumbColor = Jq.accent, activeTrackColor = Jq.accent, inactiveTrackColor = Jq.line),
            )
            LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                // 1 and 3 minutes only exist in debug builds, to test a whole session (and a break) quickly.
                items(if (BuildConfig.DEBUG) listOf(1, 3) + PRESETS else PRESETS) { preset ->
                    FocusChip(formatMinutes(preset), selected = minutes == preset) { minutes = preset }
                }
            }
        }

        Panel(title = "Breaks") {
            LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                items(BREAK_CHOICES.filter { BuildConfig.DEBUG || it.first != "debug" }) { (key, label) ->
                    FocusChip(label, selected = breakChoice == key) { breakChoice = key }
                }
            }
            val plan = breakPlanFor(breakChoice)
            val breakCount = Breaks.schedule(0, minutes * 60_000L, plan).size
            Text(
                when {
                    plan == null -> "One long stretch. Blocking stays on the whole time."
                    breakCount == 0 ->
                        "This ${formatMinutes(minutes)} session ends before its first break - make it longer than ${formatMinutes(plan.workMinutes)} to get one."
                    else ->
                        "$breakCount break${if (breakCount == 1) "" else "s"} in this ${formatMinutes(minutes)} session. " +
                            "Blocking pauses during breaks."
                },
                color = if (plan != null && breakCount == 0) Jq.bad else Jq.muted,
                style = MaterialTheme.typography.bodySmall,
            )
        }

        Panel(title = "Working on") {
            if (stories == null) {
                Text("Pair with the laptop in Settings to link this session to a story.", color = Jq.muted)
            } else {
                LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    item { FocusChip("Nothing specific", selected = storyId == null) { storyId = null } }
                    items(stories) { story ->
                        FocusChip(story.key, selected = storyId == story.id) { storyId = story.id }
                    }
                }
                stories.firstOrNull { it.id == storyId }?.let { Text(it.title, color = Jq.text) }
            }
        }

        Panel(title = "Allowed apps") {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    "${jobAppCount ?: "…"} job apps stay open, plus calls, messages and your keyboard.",
                    color = Jq.muted, modifier = Modifier.weight(1f),
                )
                TextButton(onClick = onEditApps) { Text("Edit", color = Jq.accent) }
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text("Allow the browser", color = Jq.text)
                    Text("Job apps open links in it.", color = Jq.muted, style = MaterialTheme.typography.bodySmall)
                }
                Switch(
                    checked = browserAllowed,
                    onCheckedChange = { scope.launch { container.settings.setBrowserAllowed(it) } },
                    colors = SwitchDefaults.colors(checkedTrackColor = Jq.accent),
                )
            }
        }

        PermissionsPanel(permissions)

        Button(
            enabled = permissions.current.readyToStart,
            onClick = {
                scope.launch {
                    val story = stories?.firstOrNull { it.id == storyId }
                    container.focus.start(
                        plannedMinutes = minutes,
                        storyId = story?.id,
                        storyKey = story?.key,
                        storyTitle = story?.title,
                        storyInProgress = story?.status == "in_progress",
                        breakPlan = breakPlanFor(breakChoice),
                    )
                }
            },
            colors = ButtonDefaults.buttonColors(containerColor = Jq.accent, contentColor = Jq.bg),
            modifier = Modifier.fillMaxWidth().height(52.dp),
        ) {
            Text(
                "Start ${formatMinutes(minutes)} session" + (breakLabel(breakChoice)?.let { " · $it" } ?: ""),
                textAlign = TextAlign.Center,
            )
        }
    }
}

@Composable
private fun FocusChip(label: String, selected: Boolean, onClick: () -> Unit) {
    FilterChip(
        selected = selected,
        onClick = onClick,
        label = { Text(label) },
        colors = FilterChipDefaults.filterChipColors(
            labelColor = Jq.muted,
            selectedContainerColor = Jq.accent.copy(alpha = 0.25f),
            selectedLabelColor = Jq.text,
        ),
    )
}

@Composable
private fun FocusRunning(session: FocusSessionEntity) {
    val context = LocalContext.current
    val container = context.container
    val scope = rememberCoroutineScope()
    val marks by container.focus.observeMarks(session.id).collectAsStateWithLifecycle(initialValue = emptyList())
    val now = rememberNow()
    val live = SessionEngine.live(
        session.startedAtMs, session.endsAtMs, marks, now, plan = session.breakPlan(),
    )
    val onBreak = live.onBreak
    val permissions = rememberFocusPermissions()
    var confirmGiveUp by remember { mutableStateOf(false) }
    var jobApps by remember { mutableStateOf<List<InstalledApp>>(emptyList()) }

    LaunchedEffect(live.remainingMs <= 0) {
        if (live.remainingMs <= 0) container.focus.reconcile()
    }
    LaunchedEffect(session.id) {
        // The app is in the foreground here, so this start is always permitted. It puts the
        // countdown back after a reboot or process kill that the boot receiver couldn't cover.
        FocusService.start(context)
        val allowed = container.allowList.jobApps()
        jobApps = container.allowList.launcherApps().filter { it.pkg in allowed }
    }

    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(20.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Text(session.storyKey?.let { "Working on $it" } ?: "Focus session", color = Jq.muted)
        Text(
            formatRemaining(live.remainingMs),
            style = MaterialTheme.typography.displayLarge,
            fontFamily = FontFamily.Monospace,
            color = Jq.text,
        )
        Text("left of ${formatMinutes(session.plannedMinutes)}", color = Jq.muted)
        LinearProgressIndicator(
            progress = { (live.elapsedMs.toFloat() / (session.plannedMinutes * 60_000f)).coerceIn(0f, 1f) },
            color = Jq.accent,
            trackColor = Jq.line,
            modifier = Modifier.fillMaxWidth(),
        )
        if (onBreak != null) {
            Text(
                "Break · ${formatRemaining(onBreak.endMs - now)} left · use any app",
                color = Jq.accent, style = MaterialTheme.typography.titleMedium,
            )
        } else {
            live.nextBreak?.let {
                Text("Next break in ${formatRemaining(it.startMs - now)}", color = Jq.muted)
            }
        }

        Panel {
            ResultRow("Focused so far", formatDuration(live.soFar.focusedSec))
            ResultRow("Blocked apps opened", "${live.soFar.blockHits}")
            if (live.soFar.breakSec > 0) ResultRow("Breaks", formatDuration(live.soFar.breakSec))
        }

        if (!permissions.current.blockerReady) {
            Text(
                "The app blocker's permissions are off - switching them off ends the session.",
                color = Jq.bad, textAlign = TextAlign.Center,
            )
        }

        if (jobApps.isNotEmpty()) {
            Panel(title = "Job apps") {
                LazyRow(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    items(jobApps) { app ->
                        AppShortcut(app.pkg, app.label) {
                            context.packageManager.getLaunchIntentForPackage(app.pkg)?.let {
                                context.startActivity(it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                            }
                        }
                    }
                }
            }
        }

        HoldToEnd { confirmGiveUp = true }
    }

    if (confirmGiveUp) {
        AlertDialog(
            onDismissRequest = { confirmGiveUp = false },
            containerColor = Jq.panel,
            title = { Text("End this session?", color = Jq.text) },
            text = {
                Text(
                    "The ${live.soFar.focusedSec / 60} minutes you've focused so far are still saved.",
                    color = Jq.muted,
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    confirmGiveUp = false
                    scope.launch { container.focus.giveUp("Ended in the app") }
                }) { Text("End session", color = Jq.bad) }
            },
            dismissButton = {
                TextButton(onClick = { confirmGiveUp = false }) { Text("Keep going", color = Jq.accent) }
            },
        )
    }
}

/** Ending early takes a deliberate press-and-hold, never a stray tap. */
@Composable
private fun HoldToEnd(onHeld: () -> Unit) {
    var holding by remember { mutableStateOf(false) }
    val progress = remember { Animatable(0f) }
    LaunchedEffect(holding) {
        if (holding) {
            progress.animateTo(1f, tween(1500, easing = LinearEasing))
            onHeld()
            progress.snapTo(0f)
        } else {
            progress.animateTo(0f, tween(200))
        }
    }
    val shape = RoundedCornerShape(26.dp)
    Box(
        Modifier
            .fillMaxWidth()
            .height(52.dp)
            .clip(shape)
            .border(1.dp, Jq.line, shape)
            .pointerInput(Unit) {
                detectTapGestures(onPress = {
                    holding = true
                    tryAwaitRelease()
                    holding = false
                })
            },
        contentAlignment = Alignment.Center,
    ) {
        Box(
            Modifier
                .align(Alignment.CenterStart)
                .fillMaxHeight()
                .fillMaxWidth(progress.value)
                .background(Jq.bad.copy(alpha = 0.35f))
        )
        Text(if (holding) "Keep holding…" else "Hold to end early", color = Jq.muted)
    }
}

@Composable
private fun FocusResult(session: FocusSessionEntity, onDone: () -> Unit) {
    val completed = session.state == FocusState.COMPLETED
    Column(
        Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(24.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(14.dp, Alignment.CenterVertically),
    ) {
        Text(
            if (completed) "Session complete" else "Session ended early",
            style = MaterialTheme.typography.headlineSmall,
            color = Jq.text,
        )
        Text(
            formatDuration(session.focusedSec),
            style = MaterialTheme.typography.displaySmall,
            color = if (completed) Jq.good else Jq.accent,
        )
        Text(
            if (completed) "focused" else "${session.endReason ?: "Ended early"} · focused time is still saved",
            color = Jq.muted, textAlign = TextAlign.Center,
        )
        Panel {
            ResultRow("Planned", formatMinutes(session.plannedMinutes))
            ResultRow("Blocked apps opened", "${session.blockHits}")
            if (session.distractedSec > 0) ResultRow("Time on blocked apps", formatDuration(session.distractedSec))
            session.storyKey?.let { ResultRow("Story", it) }
        }
        Button(
            onClick = onDone,
            colors = ButtonDefaults.buttonColors(containerColor = Jq.accent, contentColor = Jq.bg),
            modifier = Modifier.fillMaxWidth().height(52.dp),
        ) { Text("Done") }
    }
}

@Composable
private fun ResultRow(label: String, value: String) {
    Row(Modifier.fillMaxWidth()) {
        Text(label, color = Jq.muted, modifier = Modifier.weight(1f))
        Text(value, color = Jq.text)
    }
}

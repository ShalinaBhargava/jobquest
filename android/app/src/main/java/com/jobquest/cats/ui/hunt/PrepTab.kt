package com.jobquest.cats.ui.hunt

import android.util.Log
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.repeatOnLifecycle
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import com.jobquest.cats.container
import com.jobquest.cats.net.PrepBlock
import com.jobquest.cats.net.PrepGuide
import com.jobquest.cats.net.PrepGuides
import com.jobquest.cats.net.Remote
import com.jobquest.cats.ui.components.Chip
import com.jobquest.cats.ui.components.Muted
import com.jobquest.cats.ui.components.Panel
import com.jobquest.cats.ui.components.ProgressBar
import com.jobquest.cats.ui.components.RefreshList
import com.jobquest.cats.ui.components.RemoteBlock
import com.jobquest.cats.ui.components.rememberRemote
import com.jobquest.cats.ui.theme.Jq
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * Interview prep guides from the laptop's data/prep folder. Loaded cache-first like every
 * tab, so a guide opened once can be studied offline; marks go through the outbox.
 */
@Composable
fun PrepTab() {
    var slug by rememberSaveable { mutableStateOf<String?>(null) }
    val open = slug
    if (open == null) {
        GuideList(onOpen = { slug = it })
    } else {
        BackHandler { slug = null }
        GuideView(open, onBack = { slug = null })
    }
}

@Composable
private fun GuideList(onOpen: (String) -> Unit) {
    var tick by remember { mutableIntStateOf(0) }
    val guides = rememberRemote("/api/prep", PrepGuides.serializer(), tick)
    RefreshList(refreshing = guides is Remote.Loading, onRefresh = { tick++ }) {
        item {
            RemoteBlock(guides, onRetry = { tick++ }) { data ->
                if (data.guides.isEmpty()) {
                    Panel(title = "Prep") { Muted("No study guides on the laptop yet.") }
                }
                val (interviews, banks) = data.guides.partition { it.kind != "bank" }
                if (interviews.isNotEmpty()) Muted("INTERVIEWS")
                interviews.forEach { GuideRow(it, onOpen) }
                if (banks.isNotEmpty()) Muted("QUESTION BANKS")
                banks.forEach { GuideRow(it, onOpen) }
            }
        }
    }
}

@Composable
private fun GuideRow(g: PrepGuide, onOpen: (String) -> Unit) {
    Panel(Modifier.clickable { onOpen(g.slug) }) {
        Text(g.company ?: g.title, style = MaterialTheme.typography.titleMedium)
        g.interview?.let { iv ->
            Text(
                listOfNotNull(iv.whenLabel, daysLabel(iv.daysAway)).joinToString(" · "),
                color = Jq.accent, style = MaterialTheme.typography.bodySmall,
            )
        }
        if (g.company != null) Muted(g.title)
        ProgressBar(if (g.cardCount > 0) 100.0 * g.known / g.cardCount else 0.0, color = Jq.good)
        Muted("${g.known}/${g.cardCount} known" + if (g.review > 0) " · ${g.review} to review" else "")
    }
}

/**
 * While a guide is open and the app is in the foreground, tell the laptop every minute that
 * this minute was spent studying; it logs the time against that interview's prep story. It
 * stops on pause, so a guide left open in the background logs nothing, and a missed beat is
 * simply lost rather than queued - stale study time is worth nothing.
 */
@Composable
private fun StudyBeat(slug: String) {
    val client = LocalContext.current.container.client
    val owner = LocalLifecycleOwner.current
    LaunchedEffect(slug, owner) {
        owner.repeatOnLifecycle(Lifecycle.State.RESUMED) {
            while (true) {
                delay(60_000)
                try {
                    client.post("/api/prep/study", """{"slug":"$slug","seconds":60,"device":"phone"}""")
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    Log.d("PrepTab", "study beat skipped: ${e.message}")
                }
            }
        }
    }
}

private enum class Show(val label: String) { All("All"), Review("To review"), New("Not studied") }

@Composable
private fun GuideView(slug: String, onBack: () -> Unit) {
    var tick by remember { mutableIntStateOf(0) }
    val remote = rememberRemote("/api/prep/$slug", PrepGuide.serializer(), tick)
    val sync = LocalContext.current.container.sync
    val scope = rememberCoroutineScope()
    // Marks made here win over the cached copy until the next fetch brings them back.
    val marks = remember(slug) { mutableStateMapOf<String, String?>() }
    var show by rememberSaveable { mutableStateOf(Show.All) }
    // The deck is fixed when a quiz starts, so marking a card doesn't pull it out mid-quiz.
    var quiz by rememberSaveable { mutableStateOf<List<String>?>(null) }

    fun stateOf(card: PrepBlock) = if (card.id in marks) marks[card.id] else card.state
    fun mark(card: PrepBlock, state: String?) {
        marks[card.id] = state
        scope.launch {
            sync.send("PREP_MARK", "prep:${card.id}", "/api/prep/cards/${card.id}", """{"state":${state?.let { "\"$it\"" } ?: "null"}}""")
        }
    }
    fun visible(card: PrepBlock) = when (show) {
        Show.All -> true
        Show.Review -> stateOf(card) == "review"
        Show.New -> stateOf(card) == null
    }

    StudyBeat(slug)

    RemoteBlock(remote, onRetry = { tick++ }) { guide ->
        val cards = guide.sections.flatMap { s -> s.blocks.filter { it.type == "card" }.map { s.title to it } }
        quiz?.let { ids ->
            BackHandler { quiz = null }
            Quiz(cards.filter { it.second.id in ids }, ::stateOf, ::mark, onExit = { quiz = null })
            return@RemoteBlock
        }
        RefreshList(refreshing = remote is Remote.Loading, onRefresh = { tick++ }) {
            item {
                Panel {
                    TextButton(onClick = onBack) { Text("← All guides") }
                    Text(guide.title, style = MaterialTheme.typography.titleLarge)
                    if (guide.summary.isNotBlank()) Muted(guide.summary)
                    guide.interview?.let { iv ->
                        Text(
                            listOfNotNull(iv.whenLabel, daysLabel(iv.daysAway)).joinToString(" · "),
                            color = Jq.accent,
                        )
                    }
                    val known = cards.count { stateOf(it.second) == "known" }
                    val review = cards.count { stateOf(it.second) == "review" }
                    ProgressBar(if (cards.isNotEmpty()) 100.0 * known / cards.size else 0.0, color = Jq.good)
                    Muted("$known known · $review to review · ${cards.size} cards")
                    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Show.entries.forEach { s ->
                            FilterChip(
                                selected = show == s, onClick = { show = s }, label = { Text(s.label) },
                                colors = FilterChipDefaults.filterChipColors(selectedContainerColor = Jq.accent.copy(alpha = 0.25f)),
                            )
                        }
                    }
                    Button(
                        onClick = { quiz = cards.filter { visible(it.second) }.map { it.second.id } },
                        enabled = cards.any { visible(it.second) },
                        colors = ButtonDefaults.buttonColors(containerColor = Jq.accent),
                    ) { Text("Quiz me") }
                }
            }
            guide.sections.forEach { section ->
                val blocks = section.blocks.filter { it.type != "card" && show == Show.All || it.type == "card" && visible(it) }
                if (blocks.isEmpty()) return@forEach
                item(key = "h-${section.anchor}") {
                    Text(section.title, style = MaterialTheme.typography.titleLarge, modifier = Modifier.padding(top = 8.dp))
                }
                blocks.forEachIndexed { i, block ->
                    item(key = "b-${section.anchor}-$i") {
                        if (block.type == "card") {
                            Flashcard(block, stateOf(block), onMark = { mark(block, it) })
                        } else {
                            Panel { Markdown(block.md) }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun Flashcard(card: PrepBlock, state: String?, onMark: (String?) -> Unit) {
    var open by rememberSaveable(card.id) { mutableStateOf(false) }
    Panel(Modifier.clickable { open = !open }) {
        Row(verticalAlignment = Alignment.Top, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            StateDot(state, Modifier.padding(top = 6.dp))
            Text(card.q, style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
        }
        if (card.tags.isNotEmpty()) {
            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) { card.tags.take(4).forEach { Chip(it, Jq.muted) } }
        }
        if (open) {
            Markdown(card.answer)
            MarkButtons(state, onMark)
        } else {
            Muted("Tap to reveal the answer")
        }
    }
}

@Composable
private fun MarkButtons(state: String?, onMark: (String?) -> Unit) {
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        MarkButton("Got it", state == "known", Jq.good) { onMark(if (state == "known") null else "known") }
        MarkButton("Review again", state == "review", Jq.warn) { onMark(if (state == "review") null else "review") }
    }
}

@Composable
private fun MarkButton(label: String, on: Boolean, color: Color, onClick: () -> Unit) {
    if (on) {
        Button(onClick = onClick, colors = ButtonDefaults.buttonColors(containerColor = color, contentColor = Jq.bg)) { Text(label) }
    } else {
        OutlinedButton(onClick = onClick) { Text(label, color = color) }
    }
}

@Composable
private fun StateDot(state: String?, modifier: Modifier = Modifier) {
    val color = when (state) { "known" -> Jq.good; "review" -> Jq.warn; else -> Color.Transparent }
    Box(modifier.size(10.dp).clip(CircleShape).background(color).border(1.5.dp, if (state == null) Jq.muted else color, CircleShape))
}

@Composable
private fun Quiz(
    deck: List<Pair<String, PrepBlock>>,
    stateOf: (PrepBlock) -> String?,
    mark: (PrepBlock, String?) -> Unit,
    onExit: () -> Unit,
) {
    var order by remember(deck.size) { mutableStateOf(deck.indices.toList()) }
    var pos by rememberSaveable { mutableIntStateOf(0) }
    var revealed by remember(pos, order) { mutableStateOf(false) }
    if (deck.isEmpty()) {
        Panel { Muted("No cards in this view."); TextButton(onClick = onExit) { Text("Back") } }
        return
    }
    val index = pos.coerceIn(0, deck.lastIndex)
    val (section, card) = deck[order[index]]
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Muted("Card ${index + 1} of ${deck.size}")
            Spacer(Modifier.weight(1f))
            TextButton(onClick = { order = deck.indices.shuffled(); pos = 0 }) { Text("Shuffle") }
            TextButton(onClick = onExit) { Text("Exit") }
        }
        Panel {
            Muted(section)
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                StateDot(stateOf(card), Modifier.padding(top = 8.dp))
                Text(card.q, style = MaterialTheme.typography.titleLarge, modifier = Modifier.weight(1f))
            }
            if (revealed) {
                Markdown(card.answer)
                MarkButtons(stateOf(card)) { state ->
                    mark(card, state)
                    if (state != null && index < deck.lastIndex) pos = index + 1
                }
            } else {
                Button(onClick = { revealed = true }, modifier = Modifier.fillMaxWidth()) { Text("Show answer") }
            }
        }
        Row {
            OutlinedButton(onClick = { pos = index - 1 }, enabled = index > 0) { Text("← Previous") }
            Spacer(Modifier.weight(1f))
            OutlinedButton(onClick = { pos = index + 1 }, enabled = index < deck.lastIndex) { Text("Next →") }
        }
    }
}

private fun daysLabel(days: Int?): String? = when (days) {
    null -> null
    0 -> "today"
    1 -> "tomorrow"
    else -> if (days > 1) "in $days days" else null
}

// ---- markdown --------------------------------------------------------------------------

private sealed interface MdPart {
    data class Heading(val text: String) : MdPart
    data class Item(val marker: String, val text: String) : MdPart
    data class Callout(val text: String) : MdPart
    data class Code(val text: String) : MdPart
    data class Para(val text: String) : MdPart
}

private val bulletPrefix = Regex("^[-*+]\\s+")
private val numberPrefix = Regex("^(\\d+)[.)]\\s+")

/**
 * The subset guides use: headings, bullets, numbered lists, callouts, fenced code, inline marks.
 * Guides are wrapped for the file, so consecutive lines join into one paragraph or list item
 * and a blank line starts the next - otherwise every wrap would show as a line break.
 */
private fun parseMarkdown(md: String): List<MdPart> {
    val parts = mutableListOf<MdPart>()
    var code: MutableList<String>? = null
    val block = StringBuilder()
    var kind = ""
    var marker = ""

    fun flush() {
        if (block.isNotEmpty()) {
            val text = block.toString()
            parts += when (kind) {
                "item" -> MdPart.Item(marker, text)
                "callout" -> MdPart.Callout(text)
                else -> MdPart.Para(text)
            }
        }
        block.setLength(0)
        kind = ""
    }

    fun start(newKind: String, text: String, newMarker: String = "") {
        flush()
        kind = newKind
        marker = newMarker
        block.append(text)
    }

    for (raw in md.lines()) {
        val line = raw.trimEnd()
        val t = line.trim()
        val open = code
        when {
            t.startsWith("```") -> if (open == null) {
                flush()
                code = mutableListOf()
            } else {
                parts += MdPart.Code(open.joinToString("\n"))
                code = null
            }
            open != null -> open += line
            t.isEmpty() -> flush()
            t.startsWith("#") -> {
                flush()
                parts += MdPart.Heading(t.trimStart('#').trim())
            }
            bulletPrefix.containsMatchIn(t) -> start("item", t.replaceFirst(bulletPrefix, ""), "•")
            numberPrefix.containsMatchIn(t) -> {
                val m = numberPrefix.find(t)!!
                start("item", t.substring(m.range.last + 1), "${m.groupValues[1]}.")
            }
            t.startsWith(">") -> {
                if (kind != "callout") start("callout", "")
                if (block.isNotEmpty()) block.append(' ')
                block.append(t.removePrefix(">").trim())
            }
            // Anything else continues the block above it: a wrapped paragraph or list item.
            kind.isNotEmpty() -> block.append(' ').append(t)
            else -> start("para", t)
        }
    }
    flush()
    code?.let { parts += MdPart.Code(it.joinToString("\n")) }
    return parts
}

@Composable
private fun Markdown(md: String) {
    val parts = remember(md) { parseMarkdown(md) }
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        for (part in parts) when (part) {
            is MdPart.Heading -> Text(inline(part.text), style = MaterialTheme.typography.titleSmall, modifier = Modifier.padding(top = 4.dp))
            is MdPart.Item -> Bullet(part.marker, part.text)
            is MdPart.Callout -> Text(
                inline(part.text),
                style = MaterialTheme.typography.bodyMedium,
                modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(8.dp))
                    .background(Jq.warn.copy(alpha = 0.12f)).padding(10.dp),
            )
            is MdPart.Code -> CodeBlock(part.text)
            is MdPart.Para -> Text(inline(part.text), style = MaterialTheme.typography.bodyMedium)
        }
    }
}

@Composable
private fun Bullet(marker: String, text: String) {
    Row {
        Text(marker, color = Jq.muted, modifier = Modifier.width(22.dp), style = MaterialTheme.typography.bodyMedium)
        Text(inline(text), style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
    }
}

@Composable
private fun CodeBlock(text: String) {
    Text(
        text,
        fontFamily = FontFamily.Monospace,
        style = MaterialTheme.typography.bodySmall,
        softWrap = false,
        modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(8.dp)).background(Color(0xFF0B0E13))
            .horizontalScroll(rememberScrollState()).padding(10.dp),
    )
}

private val inlineMark = Regex("\\*\\*(.+?)\\*\\*|`([^`]+)`|(?<!\\*)\\*([^*]+)\\*(?!\\*)")

private fun inline(text: String): AnnotatedString = buildAnnotatedString {
    var at = 0
    for (m in inlineMark.findAll(text)) {
        append(text.substring(at, m.range.first))
        val (bold, code, italic) = m.destructured
        when {
            bold.isNotEmpty() -> withStyle(SpanStyle(fontWeight = FontWeight.SemiBold, color = Jq.text)) { append(bold) }
            code.isNotEmpty() -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace, background = Jq.panel2)) { append(code) }
            else -> withStyle(SpanStyle(fontStyle = FontStyle.Italic)) { append(italic) }
        }
        at = m.range.last + 1
    }
    append(text.substring(at))
}

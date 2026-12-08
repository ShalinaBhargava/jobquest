package com.jobquest.cats.focus

import kotlin.math.max

/** One stretch of time the block screen was up (or a scheduled break). */
data class Distraction(val startMs: Long, val endMs: Long) {
    val durationMs: Long get() = endMs - startMs
}

data class FocusOutcome(
    val focusedSec: Long,
    val distractedSec: Long,
    /** Scheduled break time; neither focused nor distracted. */
    val breakSec: Long = 0,
    val blockHits: Int,
)

/**
 * How a session's time is split into focused, distracted and break time. Every number lives
 * here so the rules are one small, tested file.
 *
 * A glance at a blocked app costs only the time spent on it, and the first two very short
 * ones cost nothing - a notification tap-through should not count against you. Scheduled
 * breaks are neither focused nor distracted, and a blocked app opened in one is not a
 * distraction, because blocking is paused then.
 */
object FocusMath {
    const val MIN_MINUTES = 15
    const val MAX_MINUTES = 360
    const val FORGIVEN_HIT_MS = 5_000L
    const val FORGIVEN_HITS = 2

    fun settle(
        startMs: Long,
        endMs: Long,
        distractions: List<Distraction>,
        breaks: List<Distraction> = emptyList(),
    ): FocusOutcome {
        val end = max(endMs, startMs)
        fun clip(d: Distraction) = Distraction(d.startMs.coerceIn(startMs, end), d.endMs.coerceIn(startMs, end))
        val pauses = breaks.map(::clip).filter { it.durationMs > 0 }.sortedBy { it.startMs }
        val clipped = distractions.map(::clip).filter { it.durationMs > 0 }
        val hits = clipped.flatMap { outside(it, pauses) }.sortedBy { it.startMs }
        val blockHits = clipped.count { outside(it, pauses).isNotEmpty() }

        var forgiven = FORGIVEN_HITS
        var distractedMs = 0L
        for (hit in hits) {
            if (hit.durationMs < FORGIVEN_HIT_MS && forgiven > 0) {
                forgiven--
                continue
            }
            distractedMs += hit.durationMs
        }

        val breakMs = pauses.sumOf { it.durationMs }
        val focusedSec = max(0L, (end - startMs - distractedMs - breakMs) / 1000)
        return FocusOutcome(focusedSec, distractedMs / 1000, breakMs / 1000, blockHits)
    }

    /** The parts of [hit] that fall outside every break. */
    private fun outside(hit: Distraction, pauses: List<Distraction>): List<Distraction> =
        pauses.fold(listOf(hit)) { parts, pause ->
            parts.flatMap { part ->
                if (pause.endMs <= part.startMs || pause.startMs >= part.endMs) {
                    listOf(part)
                } else {
                    listOfNotNull(
                        Distraction(part.startMs, pause.startMs).takeIf { it.durationMs > 0 },
                        Distraction(pause.endMs, part.endMs).takeIf { it.durationMs > 0 },
                    )
                }
            }
        }
}

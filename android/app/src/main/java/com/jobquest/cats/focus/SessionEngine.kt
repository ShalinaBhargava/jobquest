package com.jobquest.cats.focus

object FocusState {
    const val ACTIVE = "ACTIVE"
    const val COMPLETED = "COMPLETED"
    const val GAVE_UP = "GAVE_UP"
}

object FocusEventType {
    const val BLOCK_SHOWN = "BLOCK_SHOWN"
    const val RETURNED = "RETURNED"
}

/** A block-screen transition, stripped of storage details. */
data class Mark(val atMs: Long, val type: String)

/** Work this many minutes, then break this many, repeating to the end of the session. */
data class BreakPlan(val workMinutes: Int, val breakMinutes: Int) {
    companion object {
        val SHORT = BreakPlan(25, 5)
        val LONG = BreakPlan(50, 10)
    }
}

object Breaks {
    /** Every break the plan puts inside [startMs, endMs); a break running past the end is cut there. */
    fun schedule(startMs: Long, endMs: Long, plan: BreakPlan?): List<Distraction> {
        if (plan == null || plan.workMinutes <= 0 || plan.breakMinutes <= 0) return emptyList()
        val work = plan.workMinutes * 60_000L
        val pause = plan.breakMinutes * 60_000L
        val out = mutableListOf<Distraction>()
        var breakStart = startMs + work
        while (breakStart < endMs) {
            out += Distraction(breakStart, minOf(breakStart + pause, endMs))
            breakStart += pause + work
        }
        return out
    }

    fun current(startMs: Long, endMs: Long, plan: BreakPlan?, nowMs: Long): Distraction? =
        schedule(startMs, endMs, plan).firstOrNull { nowMs >= it.startMs && nowMs < it.endMs }

    fun next(startMs: Long, endMs: Long, plan: BreakPlan?, nowMs: Long): Distraction? =
        schedule(startMs, endMs, plan).firstOrNull { it.startMs > nowMs }
}

data class LiveFocus(
    val elapsedMs: Long,
    val remainingMs: Long,
    val blockedNow: Boolean,
    /** The outcome if the session were allowed to complete right now. */
    val soFar: FocusOutcome,
    /** The break happening right now, if any. */
    val onBreak: Distraction? = null,
    val nextBreak: Distraction? = null,
)

/**
 * Session time is data, not a ticking counter: everything is derived from the start time,
 * the planned end and the block-screen marks, so a killed process or a reboot loses nothing.
 */
object SessionEngine {

    fun distractions(marks: List<Mark>, nowMs: Long): List<Distraction> {
        val out = mutableListOf<Distraction>()
        var openedAt: Long? = null
        for (mark in marks.sortedBy { it.atMs }) {
            when (mark.type) {
                FocusEventType.BLOCK_SHOWN -> if (openedAt == null) openedAt = mark.atMs
                FocusEventType.RETURNED -> openedAt?.let {
                    out += Distraction(it, mark.atMs)
                    openedAt = null
                }
            }
        }
        openedAt?.let { out += Distraction(it, nowMs) }
        return out
    }

    fun isDue(state: String, endsAtMs: Long, nowMs: Long): Boolean =
        state == FocusState.ACTIVE && nowMs >= endsAtMs

    fun live(
        startedAtMs: Long,
        endsAtMs: Long,
        marks: List<Mark>,
        nowMs: Long,
        plan: BreakPlan? = null,
    ): LiveFocus {
        // A clock set backwards must not produce negative time; one past the end is just the end.
        val now = nowMs.coerceIn(startedAtMs, endsAtMs)
        val outcome = FocusMath.settle(
            startedAtMs, now, distractions(marks, now),
            breaks = Breaks.schedule(startedAtMs, endsAtMs, plan),
        )
        return LiveFocus(
            elapsedMs = now - startedAtMs,
            remainingMs = endsAtMs - now,
            blockedNow = marks.maxByOrNull { it.atMs }?.type == FocusEventType.BLOCK_SHOWN,
            soFar = outcome,
            onBreak = Breaks.current(startedAtMs, endsAtMs, plan, now),
            nextBreak = Breaks.next(startedAtMs, endsAtMs, plan, now),
        )
    }
}

object AllowPolicy {
    /**
     * The first on-screen app that is not allowed, or null. Every app window counts, so a
     * blocked app cannot hide in split screen or picture-in-picture next to an allowed one.
     */
    fun blockedPackage(foreground: Collection<String>, allowed: Set<String>): String? =
        foreground.firstOrNull { it !in allowed }
}

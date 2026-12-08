package com.jobquest.cats.usage

import java.time.Instant
import java.time.ZoneId

/** One usage event, stripped of Android types so the slicing can be tested on plain data. */
data class UsageEventLite(val timeMs: Long, val type: Int, val pkg: String, val className: String?)

data class UsageSlice(val pkg: String, val startMs: Long, val endMs: Long)

/**
 * Turns Android's usage event stream into "app X was in front from A to B" slices for the
 * laptop's /api/ingest/android.
 *
 * Only *closed* slices come out: a slice still open has no end yet, and sending it clipped at
 * "now" would pin its start time on the server, whose dedup would then ignore the longer
 * version later. Each slice's start is fixed by the events alone, so sending one twice is a
 * no-op on the laptop.
 */
object UsageSlicer {
    // UsageEvents.Event constants, inlined so this stays free of Android classes.
    const val RESUMED = 1
    const val PAUSED = 2
    const val SCREEN_OFF = 16
    const val KEYGUARD_SHOWN = 17
    const val STOPPED = 23
    const val SHUTDOWN = 26
    const val STARTUP = 27

    /** Hopping between screens of one app pauses one activity and resumes the next. */
    const val MERGE_GAP_MS = 2_000L

    /** Matches the laptop's tracking.min_event_seconds. */
    const val MIN_SLICE_MS = 3_000L

    fun slice(events: List<UsageEventLite>, zone: ZoneId = ZoneId.systemDefault()): List<UsageSlice> {
        val open = LinkedHashMap<String, OpenSlice>()
        val closed = mutableListOf<UsageSlice>()

        fun close(pkg: String, atMs: Long) {
            open.remove(pkg)?.let { closed += UsageSlice(pkg, it.startMs, atMs) }
        }

        for (event in events.sortedBy { it.timeMs }) {
            when (event.type) {
                RESUMED -> open.getOrPut(event.pkg) { OpenSlice(event.timeMs) }.activities += event.className.orEmpty()
                PAUSED, STOPPED -> open[event.pkg]?.let { slice ->
                    slice.activities -= event.className.orEmpty()
                    // The app is still in front while any of its activities is resumed (multi-window).
                    if (slice.activities.isEmpty()) close(event.pkg, event.timeMs)
                }
                SCREEN_OFF, KEYGUARD_SHOWN, SHUTDOWN, STARTUP -> open.keys.toList().forEach { close(it, event.timeMs) }
            }
        }

        return merge(closed.sortedBy { it.startMs })
            .filter { it.endMs - it.startMs >= MIN_SLICE_MS }
            .flatMap { splitAtMidnight(it, zone) }
    }

    /**
     * Slices not yet on the laptop, given the end of the last slice it acknowledged. A slice
     * straddling that mark is sent from the mark on, so no second of it is counted twice.
     */
    fun pending(slices: List<UsageSlice>, uploadedUntilMs: Long): List<UsageSlice> =
        slices
            .filter { it.endMs > uploadedUntilMs }
            .map { if (it.startMs < uploadedUntilMs) it.copy(startMs = uploadedUntilMs) else it }
            .sortedBy { it.endMs }

    /** Days on the laptop are local days, so a slice across midnight is sent as two. */
    fun splitAtMidnight(slice: UsageSlice, zone: ZoneId): List<UsageSlice> {
        val out = mutableListOf<UsageSlice>()
        var start = slice.startMs
        while (true) {
            val nextMidnight = Instant.ofEpochMilli(start).atZone(zone).toLocalDate()
                .plusDays(1).atStartOfDay(zone).toInstant().toEpochMilli()
            if (slice.endMs <= nextMidnight) {
                out += UsageSlice(slice.pkg, start, slice.endMs)
                return out
            }
            out += UsageSlice(slice.pkg, start, nextMidnight)
            start = nextMidnight
        }
    }

    private fun merge(slices: List<UsageSlice>): List<UsageSlice> {
        val out = mutableListOf<UsageSlice>()
        for (slice in slices) {
            val last = out.lastOrNull()
            if (last != null && last.pkg == slice.pkg && slice.startMs - last.endMs < MERGE_GAP_MS) {
                out[out.lastIndex] = last.copy(endMs = maxOf(last.endMs, slice.endMs))
            } else {
                out += slice
            }
        }
        return out
    }

    private class OpenSlice(val startMs: Long) {
        val activities = mutableSetOf<String>()
    }
}

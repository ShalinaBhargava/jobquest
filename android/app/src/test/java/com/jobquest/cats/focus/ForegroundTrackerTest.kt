package com.jobquest.cats.focus

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ForegroundTrackerTest {
    private val paused = 2        // UsageEvents.Event.ACTIVITY_PAUSED
    private val screenOff = 16    // UsageEvents.Event.SCREEN_NON_INTERACTIVE

    @Test
    fun latestResumedAppWins() {
        val tracker = ForegroundTracker()
        assertNull(tracker.current)
        tracker.onEvent(ForegroundTracker.RESUMED, "com.linkedin.android")
        tracker.onEvent(paused, "com.linkedin.android")
        tracker.onEvent(ForegroundTracker.RESUMED, "com.google.android.youtube")
        assertEquals("com.google.android.youtube", tracker.current)
    }

    @Test
    fun otherEventsDontChangeTheFrontApp() {
        val tracker = ForegroundTracker()
        tracker.onEvent(ForegroundTracker.RESUMED, "com.naukri.jobsforme")
        tracker.onEvent(paused, "com.naukri.jobsforme")
        tracker.onEvent(screenOff, "android")
        assertEquals("com.naukri.jobsforme", tracker.current)
    }

    @Test
    fun replayingAnOverlappingWindowKeepsTheNewest() {
        // Each poll re-reads the last two seconds; events come back in time order either way.
        val tracker = ForegroundTracker()
        val window = listOf("com.a", "com.b")
        repeat(2) { window.forEach { tracker.onEvent(ForegroundTracker.RESUMED, it) } }
        assertEquals("com.b", tracker.current)
    }
}

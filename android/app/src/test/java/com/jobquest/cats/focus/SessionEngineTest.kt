package com.jobquest.cats.focus

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SessionEngineTest {
    private val shown = FocusEventType.BLOCK_SHOWN
    private val back = FocusEventType.RETURNED

    @Test
    fun marksPairIntoDistractionsAndAnOpenOneRunsToNow() {
        val marks = listOf(Mark(10, shown), Mark(20, back), Mark(30, shown), Mark(35, shown), Mark(50, back), Mark(70, shown))
        assertEquals(
            listOf(Distraction(10, 20), Distraction(30, 50), Distraction(70, 100)),
            SessionEngine.distractions(marks, nowMs = 100),
        )
    }

    @Test
    fun strayReturnWithoutABlockIsIgnored() {
        assertTrue(SessionEngine.distractions(listOf(Mark(5, back)), 100).isEmpty())
    }

    @Test
    fun dueOnlyWhenActiveAndTimeIsUp() {
        assertTrue(SessionEngine.isDue(FocusState.ACTIVE, endsAtMs = 1000, nowMs = 1000))
        assertFalse(SessionEngine.isDue(FocusState.ACTIVE, endsAtMs = 1000, nowMs = 999))
        assertFalse(SessionEngine.isDue(FocusState.GAVE_UP, endsAtMs = 1000, nowMs = 5000))
    }

    @Test
    fun clockSetBackwardsDoesNotGoNegative() {
        val live = SessionEngine.live(10_000, 10_000 + 25 * 60_000, emptyList(), nowMs = 0)
        assertEquals(0, live.elapsedMs)
        assertEquals(25 * 60_000L, live.remainingMs)
        assertEquals(0, live.soFar.focusedSec)
    }

    @Test
    fun liveReportsBlockedStateAndFocusedTime() {
        val live = SessionEngine.live(0L, 25 * 60_000, listOf(Mark(5 * 60_000, shown)), nowMs = 5 * 60_000 + 2_000)
        assertTrue(live.blockedNow)
        // The 2 seconds on the blocked app fall inside the forgiven short glances.
        assertEquals(5 * 60L + 2, live.soFar.focusedSec)
    }

    @Test
    fun breakScheduleRepeatsAndStopsAtTheEnd() {
        val m = 60_000L
        assertEquals(listOf(Distraction(25 * m, 30 * m)), Breaks.schedule(0, 50 * m, BreakPlan.SHORT))
        // A 25-minute session with 25+5 breaks never reaches its first break.
        assertTrue(Breaks.schedule(0, 25 * m, BreakPlan.SHORT).isEmpty())
        val twoHours = Breaks.schedule(0, 120 * m, BreakPlan.SHORT)
        assertEquals(4, twoHours.size)
        assertEquals(Distraction(115 * m, 120 * m), twoHours.last())
        assertTrue(Breaks.schedule(0, 120 * m, null).isEmpty())
    }

    @Test
    fun liveKnowsWhenItIsBreakTime() {
        val m = 60_000L
        val during = SessionEngine.live(0, 50 * m, emptyList(), nowMs = 27 * m, plan = BreakPlan.SHORT)
        assertEquals(Distraction(25 * m, 30 * m), during.onBreak)
        val before = SessionEngine.live(0, 50 * m, emptyList(), nowMs = 10 * m, plan = BreakPlan.SHORT)
        assertNull(before.onBreak)
        assertEquals(25 * m, before.nextBreak?.startMs)
    }

    @Test
    fun splitScreenWithABlockedAppIsBlocked() {
        val allowed = setOf("com.linkedin.android", "com.google.android.apps.nexuslauncher")
        assertEquals("com.google.android.youtube",
            AllowPolicy.blockedPackage(listOf("com.linkedin.android", "com.google.android.youtube"), allowed))
        assertNull(AllowPolicy.blockedPackage(listOf("com.linkedin.android"), allowed))
        assertNull(AllowPolicy.blockedPackage(emptyList(), allowed))
    }
}

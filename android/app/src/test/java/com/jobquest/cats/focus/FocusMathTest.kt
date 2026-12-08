package com.jobquest.cats.focus

import org.junit.Assert.assertEquals
import org.junit.Test

class FocusMathTest {
    private val m = 60_000L

    @Test
    fun anUndisturbedSessionIsAllFocus() {
        val out = FocusMath.settle(0, 50 * m, emptyList())
        assertEquals(50 * 60L, out.focusedSec)
        assertEquals(0L, out.distractedSec)
        assertEquals(0, out.blockHits)
    }

    @Test
    fun aLongGlanceCostsExactlyItsOwnTime() {
        val out = FocusMath.settle(0, 50 * m, listOf(Distraction(10 * m, 12 * m)))
        assertEquals(48 * 60L, out.focusedSec)
        assertEquals(2 * 60L, out.distractedSec)
        assertEquals(1, out.blockHits)
    }

    @Test
    fun theFirstTwoVeryShortGlancesAreFree() {
        val glances = listOf(Distraction(1 * m, 1 * m + 3_000), Distraction(2 * m, 2 * m + 3_000), Distraction(3 * m, 3 * m + 3_000))
        val out = FocusMath.settle(0, 10 * m, glances)
        // Two are forgiven; the third costs its 3 seconds. All three still count as block hits.
        assertEquals(3L, out.distractedSec)
        assertEquals(3, out.blockHits)
    }

    @Test
    fun breaksAreNeitherFocusNorDistraction() {
        val breaks = listOf(Distraction(25 * m, 30 * m))
        val out = FocusMath.settle(0, 50 * m, emptyList(), breaks)
        assertEquals(45 * 60L, out.focusedSec)
        assertEquals(5 * 60L, out.breakSec)
    }

    @Test
    fun aBlockedAppOpenedDuringABreakIsNotADistraction() {
        val breaks = listOf(Distraction(25 * m, 30 * m))
        val out = FocusMath.settle(0, 50 * m, listOf(Distraction(26 * m, 28 * m)), breaks)
        assertEquals(0L, out.distractedSec)
        assertEquals(0, out.blockHits)
    }

    @Test
    fun anOverlongGlanceStraddlingABreakOnlyCountsOutsideIt() {
        val breaks = listOf(Distraction(25 * m, 30 * m))
        val out = FocusMath.settle(0, 50 * m, listOf(Distraction(24 * m, 31 * m)), breaks)
        assertEquals(2 * 60L, out.distractedSec)
    }

    @Test
    fun anEndBeforeTheStartNeverGoesNegative() {
        val out = FocusMath.settle(10 * m, 0, emptyList())
        assertEquals(0L, out.focusedSec)
    }
}

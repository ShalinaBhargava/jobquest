package com.jobquest.cats.usage

import com.jobquest.cats.usage.UsageSlicer.KEYGUARD_SHOWN
import com.jobquest.cats.usage.UsageSlicer.PAUSED
import com.jobquest.cats.usage.UsageSlicer.RESUMED
import com.jobquest.cats.usage.UsageSlicer.SCREEN_OFF
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.ZoneOffset

class UsageSlicerTest {
    private val t0 = 1_789_380_000_000L // 2026-09-14T10:00:00Z
    private val utc = ZoneOffset.UTC
    private fun s(seconds: Double) = t0 + (seconds * 1000).toLong()
    private fun ev(seconds: Double, type: Int, pkg: String, cls: String? = "$pkg.Main") =
        UsageEventLite(s(seconds), type, pkg, cls)

    private fun slice(vararg events: UsageEventLite) = UsageSlicer.slice(events.toList(), utc)

    @Test
    fun resumeAndPauseMakeOneSlice() {
        assertEquals(
            listOf(UsageSlice("com.linkedin.android", s(0.0), s(60.0))),
            slice(ev(0.0, RESUMED, "com.linkedin.android"), ev(60.0, PAUSED, "com.linkedin.android")),
        )
    }

    @Test
    fun hoppingBetweenScreensOfOneAppIsOneSlice() {
        val app = "com.naukri.jobsforme"
        val slices = slice(
            ev(0.0, RESUMED, app, "$app.Search"),
            ev(10.0, PAUSED, app, "$app.Search"),
            ev(10.4, RESUMED, app, "$app.Detail"),
            ev(40.0, PAUSED, app, "$app.Detail"),
        )
        assertEquals(listOf(UsageSlice(app, s(0.0), s(40.0))), slices)
    }

    @Test
    fun screenOffAndLockCloseEverything() {
        assertEquals(
            listOf(UsageSlice("com.whatsapp", s(0.0), s(30.0))),
            slice(ev(0.0, RESUMED, "com.whatsapp"), UsageEventLite(s(30.0), SCREEN_OFF, "android", null)),
        )
        assertEquals(
            listOf(UsageSlice("com.whatsapp", s(0.0), s(12.0))),
            slice(ev(0.0, RESUMED, "com.whatsapp"), UsageEventLite(s(12.0), KEYGUARD_SHOWN, "android", null)),
        )
    }

    @Test
    fun anAppStillOpenIsNotSentYet() {
        assertTrue(slice(ev(0.0, RESUMED, "com.linkedin.android")).isEmpty())
    }

    @Test
    fun pauseWithoutResumeAndTinySlicesAreDropped() {
        assertTrue(slice(ev(5.0, PAUSED, "com.linkedin.android")).isEmpty())
        assertTrue(slice(ev(0.0, RESUMED, "com.x"), ev(2.0, PAUSED, "com.x")).isEmpty())
    }

    @Test
    fun splitScreenAppsOverlap() {
        val slices = slice(
            ev(0.0, RESUMED, "com.a"),
            ev(5.0, RESUMED, "com.b"),
            ev(20.0, PAUSED, "com.a"),
            ev(30.0, PAUSED, "com.b"),
        )
        assertEquals(listOf(UsageSlice("com.a", s(0.0), s(20.0)), UsageSlice("com.b", s(5.0), s(30.0))), slices)
    }

    @Test
    fun sliceAcrossMidnightIsSplit() {
        val beforeMidnight = 1_789_430_340_000L // 2026-09-14T23:59:00Z
        val slices = UsageSlicer.slice(
            listOf(
                UsageEventLite(beforeMidnight, RESUMED, "com.a", "c"),
                UsageEventLite(beforeMidnight + 120_000, PAUSED, "com.a", "c"),
            ),
            utc,
        )
        val midnight = beforeMidnight + 60_000
        assertEquals(listOf(UsageSlice("com.a", beforeMidnight, midnight), UsageSlice("com.a", midnight, beforeMidnight + 120_000)), slices)
    }

    @Test
    fun pendingSendsOnlyWhatTheLaptopHasNotSeen() {
        val slices = listOf(UsageSlice("com.a", s(0.0), s(10.0)), UsageSlice("com.b", s(12.0), s(30.0)))
        assertEquals(listOf(UsageSlice("com.b", s(12.0), s(30.0))), UsageSlicer.pending(slices, s(10.0)))
        // A slice straddling the mark is sent from the mark on.
        assertEquals(listOf(UsageSlice("com.b", s(20.0), s(30.0))), UsageSlicer.pending(slices, s(20.0)))
        assertTrue(UsageSlicer.pending(slices, s(30.0)).isEmpty())
    }
}

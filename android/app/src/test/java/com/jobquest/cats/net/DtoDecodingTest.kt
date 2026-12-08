package com.jobquest.cats.net

import kotlinx.serialization.KSerializer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Fixtures are real responses captured from the laptop server, so a renamed or retyped
 * field on either side fails here instead of as a blank dashboard on the phone.
 */
class DtoDecodingTest {

    private fun <T> decode(name: String, serializer: KSerializer<T>): T {
        val text = requireNotNull(javaClass.classLoader?.getResource("fixtures/$name.json")) {
            "missing fixture $name.json"
        }.readText()
        return JqJson.decodeFromString(serializer, text)
    }

    @Test
    fun board() {
        val board = decode("board", Board.serializer())
        assertTrue(board.weekStart.isNotEmpty())
        assertEquals(7, board.summary.daily.size)
        assertTrue(board.stories.all { it.key.isNotEmpty() })
    }

    @Test
    fun summaries() {
        assertTrue(decode("today", DaySummary.serializer()).date.isNotEmpty())
        assertEquals(7, decode("week", WeekSummary.serializer()).daily.size)
        assertTrue(decode("streak", StreakResponse.serializer()).days >= 0)
    }

    @Test
    fun devices() {
        assertEquals("laptop", decode("device_laptop", DeviceSummary.serializer()).device)
        assertEquals("phone", decode("device_phone", DeviceSummary.serializer()).device)
        assertEquals(1, decode("devices", DevicesInfo.serializer()).apiVersion)
    }

    @Test
    fun categories() {
        val c = decode("categories", Categories.serializer())
        assertEquals("networking", c.android["com.linkedin.android"])
        assertTrue("applications" in c.productive)
        assertTrue(c.categories.getValue("applications").productive)
    }

    @Test
    fun epicAndPipeline() {
        assertEquals(13, decode("epic_overview", EpicOverview.serializer()).series.size)
        assertTrue(decode("epics", EpicsResponse.serializer()).epics.isNotEmpty())
        decode("applications", ApplicationsResponse.serializer())
        decode("interviews", InterviewsResponse.serializer())
        decode("alerts", AlertsResponse.serializer())
        decode("report", ReportResponse.serializer())
    }
}

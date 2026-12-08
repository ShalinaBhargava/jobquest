@file:OptIn(ExperimentalSerializationApi::class)

package com.jobquest.cats.net

import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNamingStrategy

/**
 * The laptop speaks snake_case and adds fields over time. Unknown keys are ignored and every
 * field has a default, so an older app keeps working against a newer server.
 */
val JqJson = Json {
    ignoreUnknownKeys = true
    coerceInputValues = true
    explicitNulls = false
    namingStrategy = JsonNamingStrategy.SnakeCase
}

@Serializable
data class TopItem(
    val key: String = "",
    val category: String? = null,
    val hours: Double = 0.0,
    val events: Int = 0,
)

@Serializable
data class DaySummary(
    val date: String = "",
    val loggedHours: Double = 0.0,
    val totalTrackedHours: Double = 0.0,
    val distractionHours: Double = 0.0,
    val dailyTarget: Double = 0.0,
    val pct: Double = 0.0,
    val firstLogin: String? = null,
    val lastLogout: String? = null,
    val byCategory: Map<String, Double> = emptyMap(),
    val topDomains: List<TopItem> = emptyList(),
    val topApps: List<TopItem> = emptyList(),
)

@Serializable
data class CategoryHours(val hours: Double = 0.0, val productive: Boolean = false)

@Serializable
data class DayHours(val productive: Double = 0.0, val total: Double = 0.0)

@Serializable
data class Task(
    val id: Int,
    val storyId: Int = 0,
    val title: String = "",
    val status: String = "todo",
    val completedAt: String? = null,
)

@Serializable
data class Story(
    val id: Int,
    val key: String = "",
    val title: String = "",
    val description: String? = null,
    val status: String = "todo",
    val priority: Int = 3,
    val category: String? = null,
    val epicId: Int? = null,
    val epicKey: String? = null,
    val targetHours: Double = 0.0,
    val loggedHours: Double = 0.0,
    val pct: Double = 0.0,
    val dueDate: String? = null,
    val daysLeft: Int? = null,
    val overdue: Boolean = false,
    val atRisk: Boolean = false,
    val tasks: List<Task> = emptyList(),
)

@Serializable
data class WeekSummary(
    val weekStart: String = "",
    val weekEnd: String = "",
    val targetHours: Double = 0.0,
    val loggedHours: Double = 0.0,
    val totalTrackedHours: Double = 0.0,
    val distractionHours: Double = 0.0,
    val expectedHours: Double = 0.0,
    val hoursPct: Double = 0.0,
    val paceDelta: Double = 0.0,
    val onPace: Boolean = false,
    val elapsedPct: Double = 0.0,
    val storiesTotal: Int = 0,
    val storiesDone: Int = 0,
    val overdue: List<Story> = emptyList(),
    val atRisk: List<Story> = emptyList(),
    val byCategory: Map<String, CategoryHours> = emptyMap(),
    val daily: Map<String, DayHours> = emptyMap(),
)

@Serializable
data class Epic(
    val id: Int,
    val key: String = "",
    val title: String = "",
    val description: String? = null,
    val status: String = "active",
    val targetDate: String? = null,
    val storiesTotal: Int = 0,
    val storiesDone: Int = 0,
    val pct: Double = 0.0,
    val daysLeft: Int? = null,
)

@Serializable
data class Board(
    val weekStart: String = "",
    val epic: Epic? = null,
    val stories: List<Story> = emptyList(),
    val summary: WeekSummary = WeekSummary(),
)

@Serializable
data class DeviceHours(val total: Double = 0.0, val productive: Double = 0.0, val productivePct: Double = 0.0)

@Serializable
data class Engagement(val activeHours: Double = 0.0, val passiveHours: Double = 0.0)

@Serializable
data class DeviceCategory(
    val category: String = "",
    val label: String = "",
    val hours: Double = 0.0,
    val productive: Boolean = false,
)

@Serializable
data class DatedHours(val date: String = "", val productive: Double = 0.0, val total: Double = 0.0)

@Serializable
data class DeviceSummary(
    val device: String = "",
    val start: String = "",
    val end: String = "",
    val hours: DeviceHours = DeviceHours(),
    val engagement: Engagement = Engagement(),
    val categories: List<DeviceCategory> = emptyList(),
    val apps: List<TopItem> = emptyList(),
    val daily: List<DatedHours> = emptyList(),
    val lastSeen: String? = null,
    val hasData: Boolean = false,
)

@Serializable
data class DevicesInfo(
    val devices: List<String> = emptyList(),
    val lanUrl: String = "",
    val authRequired: Boolean = false,
    val apiVersion: Int = 0,
)

@Serializable
data class CategoryDef(val label: String = "", val productive: Boolean = false, val color: String? = null)

@Serializable
data class Categories(
    val categories: Map<String, CategoryDef> = emptyMap(),
    val productive: List<String> = emptyList(),
    val colors: Map<String, String> = emptyMap(),
    val android: Map<String, String> = emptyMap(),
    val overrides: Map<String, String> = emptyMap(),
)

@Serializable
data class Alert(
    val id: Int,
    val level: String = "info",
    val code: String = "",
    val message: String = "",
    val storyKey: String? = null,
    val createdAt: String = "",
)

@Serializable
data class AlertsResponse(val alerts: List<Alert> = emptyList())

@Serializable
data class Report(
    val id: Int = 0,
    val kind: String = "",
    val periodStart: String = "",
    val periodEnd: String = "",
    val createdAt: String = "",
    val bodyMd: String = "",
    val engine: String = "",
)

@Serializable
data class ReportResponse(val report: Report? = null)

@Serializable
data class StreakResponse(val days: Int = 0)

@Serializable
data class EpicsResponse(val epics: List<Epic> = emptyList(), val focus: Epic? = null)

@Serializable
data class WeekPoint(
    val weekStart: String = "",
    val label: String = "",
    val hours: Double = 0.0,
    val storiesDone: Int = 0,
    val applications: Int = 0,
    val interviews: Int = 0,
    val isCurrent: Boolean = false,
)

@Serializable
data class Funnel(
    val total: Int = 0,
    val reached: Map<String, Int> = emptyMap(),
    val rejected: Int = 0,
    val ghosted: Int = 0,
    val interviewsScheduled: Int = 0,
    val interviewsDone: Int = 0,
    val responseRate: Double = 0.0,
    val interviewRate: Double = 0.0,
)

@Serializable
data class EpicTotals(
    val hours: Double = 0.0,
    val storiesDone: Int = 0,
    val applications: Int = 0,
    val interviews: Int = 0,
)

@Serializable
data class EpicOverview(
    val epic: Epic? = null,
    val series: List<WeekPoint> = emptyList(),
    val funnel: Funnel = Funnel(),
    val totals: EpicTotals = EpicTotals(),
    val avgHoursPerWeek: Double = 0.0,
    val hoursPerInterview: Double? = null,
)

@Serializable
data class Application(
    val id: Int,
    val company: String = "",
    val role: String = "",
    val source: String? = null,
    val status: String = "applied",
    val appliedAt: String? = null,
    val lastContactAt: String? = null,
    val url: String? = null,
    val daysQuiet: Int? = null,
    val stale: Boolean = false,
)

@Serializable
data class ApplicationsResponse(
    val applications: List<Application> = emptyList(),
    val statuses: List<String> = emptyList(),
)

@Serializable
data class Interview(
    val id: Int,
    val company: String = "",
    val role: String? = null,
    val kind: String? = null,
    val scheduledAt: String? = null,
    val location: String? = null,
    val status: String = "scheduled",
    val daysAway: Int? = null,
    val whenLabel: String? = null,
)

@Serializable
data class RemoteFocusSession(
    val clientUuid: String = "",
    val startedAt: String = "",
    val plannedMinutes: Double = 0.0,
    val focusedMinutes: Double = 0.0,
    val completed: Int = 0,
    val gaveUp: Int = 0,
    val blockedAttempts: Int = 0,
)

@Serializable
data class FocusTotals(val count: Int = 0, val completed: Int = 0, val focusedHours: Double = 0.0)

@Serializable
data class FocusSessionsResponse(
    val sessions: List<RemoteFocusSession> = emptyList(),
    val totals: FocusTotals = FocusTotals(),
)

@Serializable
data class InterviewsResponse(
    val upcoming: List<Interview> = emptyList(),
    val undated: List<Interview> = emptyList(),
    val past: List<Interview> = emptyList(),
)

// ---- prep ------------------------------------------------------------------------------

@Serializable
data class PrepInterview(
    val scheduledAt: String? = null,
    val whenLabel: String? = null,
    val daysAway: Int? = null,
    val location: String? = null,
)

@Serializable
data class PrepBlock(
    /** "md" for reading text, "card" for a question whose [answer] stays hidden until asked. */
    val type: String = "md",
    val md: String = "",
    val id: String = "",
    val q: String = "",
    val tags: List<String> = emptyList(),
    val answer: String = "",
    val state: String? = null,
)

@Serializable
data class PrepSection(
    val title: String = "",
    val anchor: String = "",
    val blocks: List<PrepBlock> = emptyList(),
)

@Serializable
data class PrepGuide(
    val slug: String = "",
    val title: String = "",
    val company: String? = null,
    val kind: String = "interview",
    val summary: String = "",
    val cardCount: Int = 0,
    val known: Int = 0,
    val review: Int = 0,
    val interview: PrepInterview? = null,
    val sections: List<PrepSection> = emptyList(),
)

@Serializable
data class PrepGuides(val guides: List<PrepGuide> = emptyList())

// ---- Job radar --------------------------------------------------------------------------

@Serializable
data class RadarStatus(
    val enabled: Boolean = true,
    val feeds: List<String> = emptyList(),
    val manual: List<String> = emptyList(),
    val lastRun: String? = null,
    val minScore: Double = 0.6,
    val total: Int = 0,
    val new: Int = 0,
)

@Serializable
data class JobPosting(
    val id: Int,
    val source: String = "",
    val company: String = "",
    val title: String = "",
    val location: String = "",
    val url: String = "",
    val tier: String = "other",
    val score: Double = 0.0,
    val reason: String = "",
    val status: String = "new",
    val firstSeenAt: String = "",
)

@Serializable
data class RadarResponse(val radar: RadarStatus = RadarStatus(), val postings: List<JobPosting> = emptyList())

// ---- Activity ---------------------------------------------------------------------------

@Serializable
data class SiteRow(
    val domain: String = "",
    val category: String = "neutral",
    val visits: Int = 0,
    val hours: Double = 0.0,
    val lastSeen: String? = null,
)

@Serializable
data class SessionEvent(val device: String = "", val kind: String = "", val at: String = "")

@Serializable
data class ActivityResponse(
    val start: String = "",
    val end: String = "",
    val engagement: Engagement = Engagement(),
    val sites: List<SiteRow> = emptyList(),
    val sessions: List<SessionEvent> = emptyList(),
)

package com.jobquest.cats.focus

import android.content.Context
import com.jobquest.cats.data.AppDatabase
import com.jobquest.cats.data.FocusEventEntity
import com.jobquest.cats.data.FocusSessionEntity
import com.jobquest.cats.net.SyncWorker
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.util.UUID
import kotlin.math.min

fun FocusSessionEntity.breakPlan(): BreakPlan? =
    if (breakWorkMinutes != null && breakMinutes != null) BreakPlan(breakWorkMinutes, breakMinutes) else null

/**
 * The only writer of session state. Ending a session can be triggered from several places
 * at once - the service loop, the end alarm, boot, the block screen - so every transition
 * takes the same lock and re-reads the session first.
 */
class FocusRepository(
    private val context: Context,
    private val db: AppDatabase,
) {
    private val dao = db.focus()
    private val mutex = Mutex()

    fun observeActive(): Flow<FocusSessionEntity?> = dao.observeActive()
    fun observeUnseenResult(): Flow<FocusSessionEntity?> = dao.observeUnseenResult()
    fun observeHistory(limit: Int = 20): Flow<List<FocusSessionEntity>> = dao.observeHistory(limit)

    fun observeMarks(sessionId: String): Flow<List<Mark>> =
        dao.observeEvents(sessionId).map { events -> events.map { Mark(it.atMs, it.type) } }

    suspend fun active(): FocusSessionEntity? = dao.active()

    suspend fun start(
        plannedMinutes: Int,
        storyId: Int?,
        storyKey: String?,
        storyTitle: String?,
        storyInProgress: Boolean,
        breakPlan: BreakPlan? = null,
    ): FocusSessionEntity = mutex.withLock {
        dao.active()?.let { return it }
        val now = System.currentTimeMillis()
        val session = FocusSessionEntity(
            id = UUID.randomUUID().toString(),
            startedAtMs = now,
            plannedMinutes = plannedMinutes,
            endsAtMs = now + plannedMinutes * 60_000L,
            storyId = storyId,
            storyKey = storyKey,
            storyTitle = storyTitle,
            storyInProgress = storyInProgress,
            state = FocusState.ACTIVE,
            breakWorkMinutes = breakPlan?.workMinutes,
            breakMinutes = breakPlan?.breakMinutes,
        )
        dao.insert(session)
        FocusAlarms.schedule(context, session.endsAtMs)
        FocusService.start(context)
        session
    }

    suspend fun recordBlockShown(pkg: String) = record(FocusEventType.BLOCK_SHOWN, pkg)

    suspend fun recordReturned() = record(FocusEventType.RETURNED, null)

    private suspend fun record(type: String, pkg: String?) {
        val session = dao.active() ?: return
        dao.insertEvent(FocusEventEntity(sessionId = session.id, atMs = System.currentTimeMillis(), type = type, pkg = pkg))
    }

    /** Completes the active session if its time is up. Safe to call from anywhere, any number of times. */
    suspend fun reconcile(nowMs: Long = System.currentTimeMillis()): FocusSessionEntity? = mutex.withLock {
        val session = dao.active() ?: return null
        if (!SessionEngine.isDue(session.state, session.endsAtMs, nowMs)) return null
        finishLocked(session, session.endsAtMs, completed = true, reason = "Finished")
    }

    suspend fun giveUp(reason: String): FocusSessionEntity? = mutex.withLock {
        val session = dao.active() ?: return null
        val now = System.currentTimeMillis()
        // Racing the end of the session: if the time was already up, it counts as done.
        if (SessionEngine.isDue(session.state, session.endsAtMs, now)) {
            finishLocked(session, session.endsAtMs, completed = true, reason = "Finished")
        } else {
            finishLocked(session, min(now, session.endsAtMs), completed = false, reason = reason)
        }
    }

    suspend fun markResultSeen(id: String) = dao.markSeen(id)

    private suspend fun finishLocked(
        session: FocusSessionEntity,
        endMs: Long,
        completed: Boolean,
        reason: String,
    ): FocusSessionEntity {
        val marks = dao.events(session.id).map { Mark(it.atMs, it.type) }
        val outcome = FocusMath.settle(
            session.startedAtMs, endMs,
            SessionEngine.distractions(marks, endMs),
            breaks = Breaks.schedule(session.startedAtMs, session.endsAtMs, session.breakPlan()),
        )
        val done = session.copy(
            state = if (completed) FocusState.COMPLETED else FocusState.GAVE_UP,
            endedAtMs = endMs,
            focusedSec = outcome.focusedSec,
            distractedSec = outcome.distractedSec,
            blockHits = outcome.blockHits,
            endReason = reason,
        )
        dao.update(done)
        FocusAlarms.cancel(context)
        FocusNotifications.showResult(context, done)
        SyncWorker.runSoon(context)   // the session, and the usage during it, head to the laptop
        return done
    }
}

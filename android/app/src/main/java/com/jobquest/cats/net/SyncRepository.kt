package com.jobquest.cats.net

import android.app.usage.UsageEvents
import android.app.usage.UsageStatsManager
import android.content.Context
import android.util.Log
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import com.jobquest.cats.container
import com.jobquest.cats.data.AppDatabase
import com.jobquest.cats.data.FocusSessionEntity
import com.jobquest.cats.data.OutboxEntry
import com.jobquest.cats.data.SettingsStore
import com.jobquest.cats.focus.BlockerStatus
import com.jobquest.cats.focus.FocusState
import com.jobquest.cats.usage.UsageEventLite
import com.jobquest.cats.usage.UsageSlice
import com.jobquest.cats.usage.UsageSlicer
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.addJsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import java.util.concurrent.TimeUnit

sealed interface SendResult {
    data object Sent : SendResult
    data class Queued(val reason: String) : SendResult
}

data class UsageUpload(val sent: Int, val error: String?)

/**
 * Everything the phone sends to the laptop: queued changes and phone usage. The laptop is
 * often off or on another network, so nothing here assumes it's reachable - changes wait in
 * the outbox, and usage is read back from Android's own history on the next attempt.
 */
class SyncRepository(
    private val context: Context,
    db: AppDatabase,
    private val client: JobQuestClient,
    private val settings: SettingsStore,
) {
    private val outbox = db.outbox()
    private val focus = db.focus()
    private val flushLock = Mutex()
    private val usageLock = Mutex()

    fun observePending(): Flow<Int> = outbox.observeCount()

    /** Queues a change and tries to deliver it straight away. */
    suspend fun send(kind: String, dedupeKey: String, path: String, body: String = "{}"): SendResult {
        outbox.put(OutboxEntry(kind = kind, dedupeKey = dedupeKey, path = path, body = body, createdAtMs = System.currentTimeMillis()))
        val error = flush()
        return if (outbox.has(dedupeKey) == 0) SendResult.Sent else SendResult.Queued(error ?: "Laptop unreachable")
    }

    /**
     * Sends queued changes oldest first, stopping at the first one the laptop can't take right
     * now so they arrive in order. Returns what stopped it, or null when the queue is empty.
     */
    suspend fun flush(): String? = flushLock.withLock {
        queueFinishedSessions()
        val server = settings.serverUrl.first() ?: return "Not paired with a laptop"
        val queued = outbox.all()
        if (queued.isNotEmpty()) Log.i(TAG, "outbox: sending ${queued.size} to $server")
        for (entry in queued) {
            try {
                client.post(entry.path, entry.body)
                outbox.delete(entry.id)
            } catch (e: CancellationException) {
                throw e
            } catch (e: HttpStatusException) {
                if (e.code in 400..499 && e.code != 408 && e.code != 429) {
                    // The laptop refused it outright (e.g. that story was deleted); retrying can't help.
                    Log.w(TAG, "Dropping ${entry.kind} ${entry.dedupeKey}: ${e.message}")
                    outbox.delete(entry.id)
                } else {
                    return stop(entry, HuntRepository.describe(e))
                }
            } catch (e: Exception) {
                return stop(entry, HuntRepository.describe(e))
            }
        }
        settings.setLastSyncError(null)
        null
    }

    private suspend fun stop(entry: OutboxEntry, message: String): String {
        outbox.failed(entry.id, message)
        settings.setLastSyncError(message)
        return message
    }

    /** Finished sessions go to the laptop once; the outbox takes care of retries. */
    private suspend fun queueFinishedSessions() {
        for (session in focus.finishedNotQueued()) {
            outbox.put(
                OutboxEntry(
                    kind = "FOCUS_SESSION",
                    dedupeKey = "focus:${session.id}",
                    path = "/api/focus/sessions",
                    body = focusSessionBody(session),
                    createdAtMs = session.endedAtMs ?: System.currentTimeMillis(),
                )
            )
            focus.markQueued(session.id)
        }
    }

    /**
     * The laptop's Wi-Fi address comes from DHCP and changes. When it stops answering, look for
     * JobQuest on the same port elsewhere on this network and follow it - at most every half
     * hour, and only on Wi-Fi. The upload mark is kept: it's the same laptop at a new address.
     */
    suspend fun rediscover(): Boolean {
        val now = System.currentTimeMillis()
        if (now - lastRediscoveryMs < REDISCOVER_EVERY_MS) return false
        lastRediscoveryMs = now
        if (!LaptopFinder.onLocalNetwork(context)) return false
        val current = settings.serverUrl.first() ?: return false
        val port = runCatching { java.net.URI(current).port }.getOrDefault(-1).takeIf { it > 0 } ?: LaptopFinder.DEFAULT_PORT
        val found = LaptopFinder.find(context, client, settings.token.first(), port)?.trimEnd('/') ?: return false
        if (found == current) return false
        Log.i(TAG, "laptop moved: $current -> $found")
        settings.updateServerUrl(found)
        return true
    }

    /** Reads new phone usage from Android and sends the slices the laptop hasn't had. */
    suspend fun uploadUsage(nowMs: Long = System.currentTimeMillis()): UsageUpload = usageLock.withLock {
        if (settings.serverUrl.first() == null) return UsageUpload(0, "Not paired with a laptop")
        if (!BlockerStatus.hasUsageAccess(context)) return UsageUpload(0, "Usage access is off")

        val uploadedUntil = settings.usageHwmMs.first()
        // Look back past the mark so an app opened before it is still seen opening; Android
        // only keeps detailed events for a few days, so never ask further back than that.
        val from = maxOf(
            if (uploadedUntil == 0L) nowMs - FIRST_UPLOAD_MS else uploadedUntil - LOOKBACK_MS,
            nowMs - MAX_BACKFILL_MS,
        )
        val events = readEvents(from, nowMs)
        val slices = UsageSlicer.pending(UsageSlicer.slice(events), uploadedUntil)
        Log.i(TAG, "usage: ${events.size} events since $from -> ${slices.size} slices to send to ${settings.serverUrl.first()}")
        var sent = 0
        try {
            for (batch in slices.chunked(BATCH_SIZE)) {
                client.post("/api/ingest/android", ingestBody(batch))
                settings.setUsageHwm(batch.last().endMs)
                sent += batch.size
            }
            settings.setLastUsageUpload(nowMs)
            UsageUpload(sent, null)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Log.w(TAG, "usage upload stopped after $sent slices", e)
            UsageUpload(sent, HuntRepository.describe(e))
        }
    }

    private suspend fun readEvents(fromMs: Long, toMs: Long): List<UsageEventLite> = withContext(Dispatchers.IO) {
        val usage = context.getSystemService(UsageStatsManager::class.java) ?: return@withContext emptyList()
        val events = usage.queryEvents(fromMs, toMs)
        val event = UsageEvents.Event()
        val out = ArrayList<UsageEventLite>()
        while (events.hasNextEvent()) {
            events.getNextEvent(event)
            val pkg = event.packageName ?: continue
            out += UsageEventLite(event.timeStamp, event.eventType, pkg, event.className)
        }
        out
    }

    private fun ingestBody(slices: List<UsageSlice>): String = buildJsonObject {
        putJsonArray("events") {
            slices.forEach { slice ->
                // Epoch milliseconds as JSON numbers: the laptop converts them to its local time.
                addJsonObject {
                    put("package", slice.pkg)
                    put("start", slice.startMs)
                    put("end", slice.endMs)
                }
            }
        }
    }.toString()

    private fun focusSessionBody(session: FocusSessionEntity): String = buildJsonObject {
        putJsonArray("sessions") {
            addJsonObject {
                put("client_uuid", session.id)
                put("started_at", session.startedAtMs)
                session.endedAtMs?.let { put("ended_at", it) }
                put("planned_minutes", session.plannedMinutes)
                put("focused_minutes", session.focusedSec / 60.0)
                put("completed", session.state == FocusState.COMPLETED)
                put("gave_up", session.state == FocusState.GAVE_UP)
                session.storyId?.let { put("story_id", it) }
                put("blocked_attempts", session.blockHits)
                // Phone usage and laptop tracking already credit this time; a worklog would double it.
                put("log_to_story", false)
            }
        }
    }.toString()

    private companion object {
        @Volatile var lastRediscoveryMs = 0L
        const val REDISCOVER_EVERY_MS = 30 * 60_000L
        const val TAG = "JobQuestSync"
        const val BATCH_SIZE = 500
        const val FIRST_UPLOAD_MS = 24 * 3600_000L
        const val LOOKBACK_MS = 2 * 3600_000L
        const val MAX_BACKFILL_MS = 3 * 24 * 3600_000L
    }
}

/** Runs the outbox and the usage upload in the background, every 15 minutes and on demand. */
class SyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val sync = applicationContext.container.sync
        val flushError = sync.flush()
        val usage = sync.uploadUsage()
        if ((flushError == HuntRepository.UNREACHABLE || usage.error == HuntRepository.UNREACHABLE) && sync.rediscover()) {
            sync.flush()
            sync.uploadUsage()
        }
        // Same period, same laptop: anything the job radar found since last time.
        val c = applicationContext.container
        RadarNotifications.check(applicationContext, c.client, c.settings)
        // Laptop off or away is the normal case, not a failure: try again next period.
        return Result.success()
    }

    companion object {
        private val onNetwork = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

        fun schedule(context: Context) {
            WorkManager.getInstance(context).enqueueUniquePeriodicWork(
                "sync-periodic",
                ExistingPeriodicWorkPolicy.KEEP,
                PeriodicWorkRequestBuilder<SyncWorker>(15, TimeUnit.MINUTES).setConstraints(onNetwork).build(),
            )
        }

        fun runSoon(context: Context) {
            WorkManager.getInstance(context).enqueueUniqueWork(
                "sync-now",
                ExistingWorkPolicy.APPEND_OR_REPLACE,
                OneTimeWorkRequestBuilder<SyncWorker>().setConstraints(onNetwork).build(),
            )
        }
    }
}

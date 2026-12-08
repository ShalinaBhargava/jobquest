package com.jobquest.cats.focus

import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.view.WindowManager
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleService
import androidx.lifecycle.lifecycleScope
import com.jobquest.cats.container
import com.jobquest.cats.data.FocusSessionEntity
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull

/**
 * Keeps the process alive and the countdown visible for the length of a session, and - when
 * the accessibility blocker isn't available - does the blocking itself from usage access.
 *
 * Type `specialUse`, not `dataSync`: Android 15 caps dataSync services at six hours a day,
 * which is exactly the longest session.
 */
class FocusService : LifecycleService() {
    private var loop: Job? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        super.onStartCommand(intent, flags, startId)
        // Must be called promptly; the session details are filled in once they're read.
        promote(null)
        if (loop?.isActive != true) loop = lifecycleScope.launch { watch() }
        return START_STICKY
    }

    private suspend fun watch() {
        val focus = applicationContext.container.focus
        val usageBlocker = BlockController(
            this, lifecycleScope, WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY, ::goHome,
            cannotCover = setOf("com.android.settings"),
        )
        var usageJob: Job? = null
        var shownFor: String? = null
        while (true) {
            focus.reconcile()
            val session = focus.active() ?: break
            when (BlockerStatus.mode(this)) {
                BlockerMode.None -> {
                    focus.giveUp("The app blocker was switched off")
                    break
                }
                BlockerMode.Accessibility -> {
                    // The accessibility service is covering it; make sure only one blocker runs.
                    usageJob?.cancel()
                    usageBlocker.session = null
                    usageBlocker.hide(recordReturn = false)
                }
                BlockerMode.UsageAccess -> if (usageJob?.isActive != true) {
                    usageJob = lifecycleScope.launch { blockWithUsageAccess(usageBlocker, session) }
                }
            }
            if (shownFor != session.id) {
                promote(session)
                shownFor = session.id
            }
            val untilEnd = session.endsAtMs - System.currentTimeMillis()
            // Sleep until the next check, but wake at once if the session ends some other way
            // (given up, finished by the alarm), so the "Focusing" notification doesn't linger.
            withTimeoutOrNull(untilEnd.coerceIn(1_000L, 15_000L)) {
                focus.observeActive().first { it?.id != session.id }
            }
        }
        usageJob?.cancel()
        usageBlocker.session = null
        usageBlocker.hide(recordReturn = false)
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private suspend fun blockWithUsageAccess(blocker: BlockController, session: FocusSessionEntity) {
        val allowList = applicationContext.container.allowList
        val foreground = UsageForeground(this)
        blocker.session = session
        var allowedAt = 0L
        while (currentCoroutineContext().isActive) {
            val now = System.currentTimeMillis()
            if (now - allowedAt > ALLOW_REFRESH_MS) {
                blocker.allowed = allowList.allowedPackages()
                allowedAt = now
            }
            val front = withContext(Dispatchers.IO) { foreground.current(now) }
            blocker.update(listOfNotNull(front))
            delay(POLL_MS)
        }
    }

    /** "Back to work" from the usage-access block screen. */
    private fun goHome() {
        startActivity(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }

    private fun promote(session: FocusSessionEntity?) {
        ServiceCompat.startForeground(
            this,
            FocusNotifications.ID_ONGOING,
            FocusNotifications.ongoing(this, session),
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE
            } else {
                0
            },
        )
    }

    companion object {
        /** How often usage access is checked. A blocked app can show for about this long first. */
        private const val POLL_MS = 700L
        /** Allowed-app edits made mid-session take effect within this long. */
        private const val ALLOW_REFRESH_MS = 20_000L

        fun start(context: Context) {
            ContextCompat.startForegroundService(context, Intent(context, FocusService::class.java))
        }
    }
}

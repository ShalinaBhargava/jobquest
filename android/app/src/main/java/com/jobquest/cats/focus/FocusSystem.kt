package com.jobquest.cats.focus

import android.Manifest
import android.annotation.SuppressLint
import android.app.AlarmManager
import android.app.AppOpsManager
import android.os.Process
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.provider.Settings
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.jobquest.cats.MainActivity
import com.jobquest.cats.R
import com.jobquest.cats.container
import com.jobquest.cats.data.FocusSessionEntity
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch

enum class BlockerMode { Accessibility, UsageAccess, None }

object BlockerStatus {
    /** Whether the user has the blocker switched on in accessibility settings. */
    fun isEnabled(context: Context): Boolean {
        val expected = ComponentName(context, BlockerService::class.java)
        val raw = Settings.Secure.getString(context.contentResolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES)
            ?: return false
        return raw.split(':').any { ComponentName.unflattenFromString(it) == expected }
    }

    fun hasUsageAccess(context: Context): Boolean {
        val ops = context.getSystemService(AppOpsManager::class.java) ?: return false
        val mode = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            ops.unsafeCheckOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), context.packageName)
        } else {
            @Suppress("DEPRECATION")
            ops.checkOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), context.packageName)
        }
        return if (mode == AppOpsManager.MODE_DEFAULT) {
            context.checkSelfPermission(Manifest.permission.PACKAGE_USAGE_STATS) == PackageManager.PERMISSION_GRANTED
        } else {
            mode == AppOpsManager.MODE_ALLOWED
        }
    }

    fun canDrawOverlays(context: Context): Boolean = Settings.canDrawOverlays(context)

    /** Accessibility when it's on; otherwise usage access plus an overlay window, if both are granted. */
    fun mode(context: Context): BlockerMode = when {
        isEnabled(context) -> BlockerMode.Accessibility
        hasUsageAccess(context) && canDrawOverlays(context) -> BlockerMode.UsageAccess
        else -> BlockerMode.None
    }
}

/** Wakes the app at the planned end so the reward lands on time even if nothing else runs. */
object FocusAlarms {
    fun schedule(context: Context, atMs: Long) {
        val alarms = context.getSystemService(AlarmManager::class.java) ?: return
        val pending = pendingIntent(context)
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S || alarms.canScheduleExactAlarms()) {
            alarms.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, atMs, pending)
        } else {
            alarms.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, atMs, pending)
        }
    }

    fun cancel(context: Context) {
        context.getSystemService(AlarmManager::class.java)?.cancel(pendingIntent(context))
    }

    private fun pendingIntent(context: Context) = PendingIntent.getBroadcast(
        context, 7, Intent(context, FocusAlarmReceiver::class.java),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )
}

object FocusNotifications {
    private const val CHANNEL_ACTIVE = "focus_active"
    private const val CHANNEL_RESULT = "focus_result"
    const val ID_ONGOING = 41
    private const val ID_RESULT = 42

    fun createChannels(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_ACTIVE, "Focus session", NotificationManager.IMPORTANCE_LOW).apply {
                description = "The countdown while a session runs"
                setShowBadge(false)
            }
        )
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_RESULT, "Session results", NotificationManager.IMPORTANCE_DEFAULT)
        )
    }

    fun ongoing(context: Context, session: FocusSessionEntity?): Notification =
        NotificationCompat.Builder(context, CHANNEL_ACTIVE)
            .setSmallIcon(R.drawable.ic_stat_jobquest)
            .setContentTitle(if (session == null) "Starting focus…" else "Focusing")
            .setContentText(session?.storyKey?.let { "Working on $it" } ?: "Only job apps are open")
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setCategory(NotificationCompat.CATEGORY_STOPWATCH)
            .setContentIntent(openApp(context))
            .apply {
                if (session != null) {
                    // The system renders the countdown; nothing has to update the notification.
                    setWhen(session.endsAtMs)
                    setShowWhen(true)
                    setUsesChronometer(true)
                    setChronometerCountDown(true)
                }
            }
            .build()

    @SuppressLint("MissingPermission") // checked in canPost
    fun showResult(context: Context, session: FocusSessionEntity) {
        if (!canPost(context)) return
        val completed = session.state == FocusState.COMPLETED
        val title = if (completed) "Session complete" else "Session ended early"
        val text = "${session.focusedSec / 60} min focused · ${session.blockHits} blocked app" +
            (if (session.blockHits == 1) "" else "s") + " opened" +
            (if (completed) "" else " · ${session.endReason}")
        NotificationManagerCompat.from(context).notify(
            ID_RESULT,
            NotificationCompat.Builder(context, CHANNEL_RESULT)
                .setSmallIcon(R.drawable.ic_stat_jobquest)
                .setContentTitle(title)
                .setContentText(text)
                .setAutoCancel(true)
                .setContentIntent(openApp(context))
                .build(),
        )
    }

    private fun canPost(context: Context) = Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
        ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) ==
        PackageManager.PERMISSION_GRANTED

    private fun openApp(context: Context) = PendingIntent.getActivity(
        context, 0,
        Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
        PendingIntent.FLAG_IMMUTABLE,
    )
}

class FocusAlarmReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val pending = goAsync()
        CoroutineScope(Dispatchers.IO).launch {
            try {
                context.container.focus.reconcile()
            } finally {
                pending.finish()
            }
        }
    }
}

/** A reboot or an app update kills the service; put a still-running session back. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED && intent.action != Intent.ACTION_MY_PACKAGE_REPLACED) return
        val pending = goAsync()
        CoroutineScope(Dispatchers.IO).launch {
            try {
                val focus = context.container.focus
                focus.reconcile()
                val active = focus.active() ?: return@launch
                FocusAlarms.schedule(context, active.endsAtMs)
                try {
                    FocusService.start(context)
                } catch (e: IllegalStateException) {
                    // Background start refused; the alarm and the next app open still settle it.
                    Log.w("BootReceiver", "Could not restart focus service", e)
                }
            } finally {
                pending.finish()
            }
        }
    }
}

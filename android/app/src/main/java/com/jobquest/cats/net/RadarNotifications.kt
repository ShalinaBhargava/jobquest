package com.jobquest.cats.net

import android.Manifest
import android.annotation.SuppressLint
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Build
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.jobquest.cats.MainActivity
import com.jobquest.cats.NavRequests
import com.jobquest.cats.R
import com.jobquest.cats.data.SettingsStore
import kotlinx.coroutines.flow.first

/**
 * Turns the laptop's job-radar alerts into phone notifications. The laptop raises one
 * `job_match` (or `job_match_top`) alert per opening; this posts one notification per alert
 * id above the last one shown, so a dismissed-on-laptop alert never buzzes twice.
 */
object RadarNotifications {
    private const val CHANNEL_MATCH = "job_radar"
    private const val CHANNEL_TOP = "job_radar_top"
    private const val ID_BASE = 5000
    private const val TAG = "JobQuestRadar"
    private val CODES = setOf("job_match", "job_match_top")
    private val URL = Regex("https?://\\S+")

    fun createChannels(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java) ?: return
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_MATCH, "Job radar", NotificationManager.IMPORTANCE_DEFAULT).apply {
                description = "A new opening that fits your targeting"
            }
        )
        nm.createNotificationChannel(
            NotificationChannel(CHANNEL_TOP, "Job radar · top companies", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "An opening at one of your top-tier companies"
            }
        )
    }

    /** Fetches open alerts and notifies for radar ones not yet shown. Quiet on any failure. */
    suspend fun check(context: Context, client: JobQuestClient, settings: SettingsStore) {
        if (!canPost(context)) return
        val body = try {
            client.get("/api/alerts?limit=50")
        } catch (e: Exception) {
            return   // laptop away: the alerts will still be there next period
        }
        val alerts = runCatching { JqJson.decodeFromString(AlertsResponse.serializer(), body).alerts }
            .getOrElse { return }
        val shown = settings.radarAlertHwm.first()
        val fresh = alerts.filter { it.code in CODES && it.id > shown }.sortedBy { it.id }
        if (fresh.isEmpty()) return
        if (shown == 0L) {
            // First run after install: don't replay the backlog, just start from here.
            settings.setRadarAlertHwm(fresh.last().id.toLong())
            return
        }
        for (alert in fresh) post(context, alert)
        settings.setRadarAlertHwm(fresh.last().id.toLong())
        Log.i(TAG, "notified ${fresh.size} radar alert(s)")
    }

    @SuppressLint("MissingPermission") // checked in canPost
    private fun post(context: Context, alert: Alert) {
        val top = alert.code == "job_match_top"
        val url = URL.find(alert.message)?.value
        val text = url?.let { alert.message.replace(it, "").trim() } ?: alert.message
        val (company, title) = text.split(" — ", limit = 2).let { it[0] to it.getOrElse(1) { "" } }
        // Tap opens the app on the Agent tab, where the alert lives; the posting is a button.
        val openApp = PendingIntent.getActivity(
            context, alert.id,
            Intent(context, MainActivity::class.java)
                .putExtra(NavRequests.EXTRA_OPEN, NavRequests.OPEN_AGENT)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val openPosting = url?.let {
            PendingIntent.getActivity(
                context, ID_BASE + alert.id,
                Intent(Intent.ACTION_VIEW, Uri.parse(it)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            )
        }
        NotificationManagerCompat.from(context).notify(
            ID_BASE + alert.id,
            NotificationCompat.Builder(context, if (top) CHANNEL_TOP else CHANNEL_MATCH)
                .setSmallIcon(R.drawable.ic_stat_jobquest)
                .setLargeIcon(BitmapFactory.decodeResource(context.resources, R.drawable.ic_jobquest_logo))
                .setContentTitle(if (top) "⭐ $company is hiring" else "$company is hiring")
                .setContentText(title)
                .setStyle(NotificationCompat.BigTextStyle().bigText(title))
                .setAutoCancel(true)
                .setContentIntent(openApp)
                .apply { if (openPosting != null) addAction(0, "Open posting", openPosting) }
                .build(),
        )
    }

    private fun canPost(context: Context) = Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
        ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) ==
        PackageManager.PERMISSION_GRANTED
}

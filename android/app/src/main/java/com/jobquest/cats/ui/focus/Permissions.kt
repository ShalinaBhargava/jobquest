package com.jobquest.cats.ui.focus

import com.jobquest.cats.ui.theme.Jq
import com.jobquest.cats.ui.components.Panel
import android.Manifest
import android.app.AlarmManager
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import com.jobquest.cats.focus.BlockerStatus

data class FocusPermissions(
    val notifications: Boolean,
    val accessibilityBlocker: Boolean,
    val usageAccess: Boolean,
    val overlay: Boolean,
    val exactAlarms: Boolean,
    val batteryUnrestricted: Boolean,
) {
    /** Either blocker will do: accessibility, or usage access plus drawing over other apps. */
    val blockerReady: Boolean get() = accessibilityBlocker || (usageAccess && overlay)

    /** Notifications carry the countdown; without a blocker a session blocks nothing. */
    val readyToStart: Boolean get() = notifications && blockerReady
}

class PermissionState(val current: FocusPermissions, val refresh: () -> Unit)

/** Re-checked every time the app comes back from a settings screen. */
@Composable
fun rememberFocusPermissions(): PermissionState {
    val context = LocalContext.current
    var tick by remember { mutableIntStateOf(0) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { tick++ }
    val current = remember(tick) { readPermissions(context) }
    return PermissionState(current) { tick++ }
}

private fun readPermissions(context: Context) = FocusPermissions(
    notifications = Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
        ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) ==
        PackageManager.PERMISSION_GRANTED,
    accessibilityBlocker = BlockerStatus.isEnabled(context),
    usageAccess = BlockerStatus.hasUsageAccess(context),
    overlay = BlockerStatus.canDrawOverlays(context),
    exactAlarms = Build.VERSION.SDK_INT < Build.VERSION_CODES.S ||
        context.getSystemService(AlarmManager::class.java)?.canScheduleExactAlarms() == true,
    batteryUnrestricted = context.getSystemService(PowerManager::class.java)
        ?.isIgnoringBatteryOptimizations(context.packageName) == true,
)

/** Opens a settings screen for this app, falling back to the general screen where the per-app one doesn't exist. */
private fun openSettings(context: Context, action: String, perApp: Boolean = true) {
    val withPackage = Intent(action, Uri.parse("package:${context.packageName}"))
    try {
        context.startActivity(if (perApp) withPackage else Intent(action))
    } catch (e: ActivityNotFoundException) {
        context.startActivity(Intent(action))
    }
}

@Composable
fun PermissionsPanel(state: PermissionState) {
    val context = LocalContext.current
    val p = state.current
    val askNotifications = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) {
        state.refresh()
    }
    if (p.readyToStart && p.exactAlarms && p.batteryUnrestricted) return

    Panel(title = "Before your first session") {
        if (!p.notifications) {
            PermissionRow(
                title = "Notifications",
                body = "Shows the countdown and tells you when a session ends.",
                action = "Allow",
            ) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    askNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
                }
            }
        }
        if (!p.blockerReady) {
            if (!p.usageAccess) {
                PermissionRow(
                    title = "Usage access",
                    body = "Lets JobQuest see which app is in front during a session, so it knows " +
                        "what to block. It stays on your phone.",
                    action = "Allow",
                ) { openSettings(context, Settings.ACTION_USAGE_ACCESS_SETTINGS) }
            }
            if (!p.overlay) {
                PermissionRow(
                    title = "Display over other apps",
                    body = "Puts the block screen over apps that aren't job apps.",
                    action = "Allow",
                ) { openSettings(context, Settings.ACTION_MANAGE_OVERLAY_PERMISSION) }
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    "Or use the accessibility blocker instead, if your phone allows it " +
                        "(Advanced Protection doesn't).",
                    style = MaterialTheme.typography.bodySmall,
                    color = Jq.muted,
                    modifier = Modifier.weight(1f),
                )
                TextButton(onClick = { openSettings(context, Settings.ACTION_ACCESSIBILITY_SETTINGS, perApp = false) }) {
                    Text("Accessibility", color = Jq.accent)
                }
            }
        }
        if (!p.exactAlarms) {
            PermissionRow(
                title = "Exact end time (optional)",
                body = "Without it the end-of-session reward can arrive a few minutes late.",
                action = "Allow",
            ) { openSettings(context, Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM) }
        }
        if (!p.batteryUnrestricted) {
            PermissionRow(
                title = "Unrestricted battery (optional)",
                body = "Some phones stop long sessions to save battery. Set JobQuest to Unrestricted.",
                action = "Open",
            ) { openSettings(context, Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS, perApp = false) }
        }
    }
}

@Composable
private fun PermissionRow(title: String, body: String, action: String, onClick: () -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Column(Modifier.weight(1f)) {
            Text(title, color = Jq.text, style = MaterialTheme.typography.bodyLarge)
            Text(body, color = Jq.muted, style = MaterialTheme.typography.bodySmall)
        }
        TextButton(onClick = onClick) { Text(action, color = Jq.accent) }
    }
}

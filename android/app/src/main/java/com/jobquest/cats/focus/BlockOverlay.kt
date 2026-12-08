package com.jobquest.cats.focus

import android.app.KeyguardManager
import android.app.usage.UsageEvents
import android.app.usage.UsageStatsManager
import android.content.Context
import android.graphics.PixelFormat
import android.os.Build
import android.os.PowerManager
import android.util.Log
import android.view.WindowManager
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.platform.ComposeView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleRegistry
import androidx.lifecycle.setViewTreeLifecycleOwner
import androidx.savedstate.SavedStateRegistry
import androidx.savedstate.SavedStateRegistryController
import androidx.savedstate.SavedStateRegistryOwner
import androidx.savedstate.setViewTreeSavedStateRegistryOwner
import com.jobquest.cats.BuildConfig
import com.jobquest.cats.container
import com.jobquest.cats.data.FocusSessionEntity
import com.jobquest.cats.ui.focus.BlockScreen
import com.jobquest.cats.ui.theme.JobQuestTheme
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch

/**
 * Decides when the block screen is up and records each block against the session. Both ways
 * of watching the foreground app feed it: the accessibility service (window list) and the
 * focus service (usage events), for phones where accessibility is off limits.
 */
class BlockController(
    private val context: Context,
    private val scope: CoroutineScope,
    windowType: Int,
    private val goHome: () -> Unit,
    /**
     * Apps that hide overlay windows while they're open, so no block screen can cover them.
     * Settings does this for security - and it's also where a blocker gets switched off - so
     * the overlay blocker sends the phone home instead.
     */
    private val cannotCover: Set<String> = emptySet(),
) {
    private val overlay = BlockOverlay(context, windowType)
    private val focus = context.container.focus
    private var lastSentHomeMs = 0L

    var session: FocusSessionEntity? = null
    var allowed: Set<String> = emptySet()

    fun update(foreground: Collection<String>) {
        val current = session ?: return hide(recordReturn = false)
        if (!screenInUse()) return hide(recordReturn = true)
        // Breaks are real breaks: every app is fine until the next work stretch starts.
        if (Breaks.current(current.startedAtMs, current.endsAtMs, current.breakPlan(), System.currentTimeMillis()) != null) {
            return hide(recordReturn = true)
        }
        if (foreground.isEmpty()) return
        val blocked = AllowPolicy.blockedPackage(foreground, allowed)
        if (BuildConfig.DEBUG) Log.d(TAG, "foreground=$foreground blocked=$blocked")
        if (blocked == null) hide(recordReturn = true) else show(current, blocked)
    }

    fun hide(recordReturn: Boolean) {
        if (overlay.shownFor == null) return
        overlay.hide()
        if (recordReturn && session != null) scope.launch { focus.recordReturned() }
    }

    private fun show(current: FocusSessionEntity, pkg: String) {
        if (pkg in cannotCover) {
            hide(recordReturn = true)
            val now = System.currentTimeMillis()
            // The home screen takes a moment to come up; don't fire again while it does.
            if (now - lastSentHomeMs > SEND_HOME_EVERY_MS) {
                lastSentHomeMs = now
                goHome()
            }
            return
        }
        if (overlay.shownFor == pkg) return
        val wasHidden = overlay.shownFor == null
        val label = appLabel(pkg)
        val shown = overlay.show(pkg) {
            JobQuestTheme {
                val marks by focus.observeMarks(current.id).collectAsState(emptyList())
                BlockScreen(
                    appLabel = label,
                    session = current,
                    marks = marks,
                    onBackToWork = goHome,
                    onGiveUp = { scope.launch { focus.giveUp("Gave up on the block screen") } },
                )
            }
        }
        if (shown && wasHidden) scope.launch { focus.recordBlockShown(pkg) }
    }

    /** A locked or dark screen is not a distraction, whatever app was left open underneath. */
    private fun screenInUse(): Boolean {
        val power = context.getSystemService(PowerManager::class.java)
        val keyguard = context.getSystemService(KeyguardManager::class.java)
        return power?.isInteractive != false && keyguard?.isKeyguardLocked != true
    }

    private fun appLabel(pkg: String): String = try {
        val pm = context.packageManager
        pm.getApplicationLabel(pm.getApplicationInfo(pkg, 0)).toString()
    } catch (e: Exception) {
        pkg
    }

    private companion object {
        const val TAG = "FocusBlocker"
        const val SEND_HOME_EVERY_MS = 2_000L
    }
}

/** A full-screen Compose view in its own window; the window type decides which permission it needs. */
class BlockOverlay(private val context: Context, private val windowType: Int) {
    private val windowManager = context.getSystemService(WindowManager::class.java)
    private var view: ComposeView? = null
    private var owner: OverlayOwner? = null

    var shownFor: String? = null
        private set

    fun show(pkg: String, content: @Composable () -> Unit): Boolean {
        if (view != null) hide()
        val lifecycleOwner = OverlayOwner().also { it.start() }
        val composeView = ComposeView(context).apply {
            setViewTreeLifecycleOwner(lifecycleOwner)
            setViewTreeSavedStateRegistryOwner(lifecycleOwner)
            setContent(content)
        }
        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            windowType,
            WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
            PixelFormat.TRANSLUCENT,
        ).apply {
            // Cover the status bar and notch too, or a strip of the blocked app shows above the block screen.
            layoutInDisplayCutoutMode = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS
            } else {
                WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) setFitInsetsTypes(0)
        }
        return try {
            windowManager.addView(composeView, params)
            view = composeView
            owner = lifecycleOwner
            shownFor = pkg
            true
        } catch (e: RuntimeException) {
            // Overlay permission revoked mid-session, or the accessibility token went away.
            Log.w("FocusBlocker", "Could not show the block screen", e)
            lifecycleOwner.stop()
            false
        }
    }

    fun hide() {
        view?.let { runCatching { windowManager.removeView(it) } }
        owner?.stop()
        view = null
        owner = null
        shownFor = null
    }
}

/** Compose needs a lifecycle and saved-state owner; a service window has neither by default. */
private class OverlayOwner : SavedStateRegistryOwner {
    private val registry = LifecycleRegistry(this)
    private val controller = SavedStateRegistryController.create(this)

    override val lifecycle: Lifecycle get() = registry
    override val savedStateRegistry: SavedStateRegistry get() = controller.savedStateRegistry

    fun start() {
        controller.performAttach()
        controller.performRestore(null)
        registry.currentState = Lifecycle.State.RESUMED
    }

    fun stop() {
        registry.currentState = Lifecycle.State.DESTROYED
    }
}

/** The most recently resumed app, folded from a stream of usage events. */
class ForegroundTracker {
    var current: String? = null
        private set

    fun onEvent(type: Int, pkg: String) {
        if (type == RESUMED) current = pkg
    }

    companion object {
        /** UsageEvents.Event.ACTIVITY_RESUMED (named MOVE_TO_FOREGROUND before API 29; same value). */
        const val RESUMED = 1
    }
}

/**
 * Which app is in front, from usage access instead of accessibility - for phones where
 * accessibility services are blocked, such as with Android's Advanced Protection on.
 */
class UsageForeground(context: Context) {
    private val usage = context.getSystemService(UsageStatsManager::class.java)
    private val tracker = ForegroundTracker()
    private var queriedUntil = 0L

    fun current(nowMs: Long): String? {
        // The first look goes back far enough to find the app already open; after that each
        // query overlaps the last slightly so an event landing on the boundary isn't missed.
        val from = if (queriedUntil == 0L) nowMs - LOOKBACK_MS else queriedUntil - OVERLAP_MS
        val events = usage?.queryEvents(from, nowMs) ?: return tracker.current
        val event = UsageEvents.Event()
        while (events.hasNextEvent()) {
            events.getNextEvent(event)
            event.packageName?.let { tracker.onEvent(event.eventType, it) }
        }
        queriedUntil = nowMs
        return tracker.current
    }

    private companion object {
        const val LOOKBACK_MS = 60 * 60_000L
        const val OVERLAP_MS = 2_000L
    }
}

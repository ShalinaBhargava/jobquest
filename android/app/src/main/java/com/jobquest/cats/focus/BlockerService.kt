package com.jobquest.cats.focus

import android.accessibilityservice.AccessibilityService
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityWindowInfo
import com.jobquest.cats.container
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/**
 * Watches which app is in front during a session and covers anything that is not a job app.
 *
 * It reads only the package name of each app window - never the content on screen - and
 * does nothing at all while no session is running. Where accessibility is not allowed, the
 * focus service does the same job from usage access instead.
 */
class BlockerService : AccessibilityService() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var blocker: BlockController? = null
    private var ticker: Job? = null
    private var pendingCheck: Job? = null

    override fun onServiceConnected() {
        val container = applicationContext.container
        val controller = BlockController(
            this, scope, WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            goHome = { performGlobalAction(GLOBAL_ACTION_HOME) },
        )
        blocker = controller
        scope.launch {
            container.focus.observeActive().collect { active ->
                controller.session = active
                if (active != null) {
                    controller.allowed = container.allowList.allowedPackages()
                    startTicker()
                } else {
                    ticker?.cancel()
                }
                evaluate()
            }
        }
        scope.launch {
            container.allowList.observeRules()
                .combine(container.settings.browserAllowed) { _, _ -> }
                .collect {
                    if (controller.session != null) {
                        controller.allowed = container.allowList.allowedPackages()
                        evaluate()
                    }
                }
        }
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        if (blocker?.session == null) return
        pendingCheck?.cancel()
        pendingCheck = scope.launch {
            delay(200)   // window changes arrive in bursts; look once they settle
            evaluate()
        }
    }

    override fun onInterrupt() = Unit

    override fun onDestroy() {
        blocker?.hide(recordReturn = false)
        scope.cancel()
        super.onDestroy()
    }

    private fun startTicker() {
        if (ticker?.isActive == true) return
        // Some app switches (e.g. from recents) raise no event we listen for; poll as a backstop.
        ticker = scope.launch {
            while (isActive) {
                delay(2_000)
                evaluate()
            }
        }
    }

    private fun evaluate() {
        val controller = blocker ?: return
        if (controller.session == null) return controller.hide(recordReturn = false)
        controller.update(foregroundPackages())
    }

    private fun foregroundPackages(): List<String> = try {
        windows
            .filter { it.type == AccessibilityWindowInfo.TYPE_APPLICATION }
            .mapNotNull { it.root?.packageName?.toString() }
            .distinct()
    } catch (e: RuntimeException) {
        emptyList()
    }
}

package com.jobquest.cats

import android.content.Intent
import kotlinx.coroutines.flow.MutableStateFlow

/**
 * One-shot navigation requests from outside Compose, e.g. a notification tap. The activity
 * drops the intent extra here; the shell and screens collect it and clear it once applied.
 */
object NavRequests {
    const val EXTRA_OPEN = "open"
    const val OPEN_AGENT = "hunt/agent"

    val pending = MutableStateFlow<String?>(null)

    fun fromIntent(intent: Intent?) {
        intent?.getStringExtra(EXTRA_OPEN)?.let { pending.value = it }
    }
}

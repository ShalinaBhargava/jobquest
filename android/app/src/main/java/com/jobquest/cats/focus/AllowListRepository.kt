package com.jobquest.cats.focus

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.provider.AlarmClock
import android.provider.Settings
import android.provider.Telephony
import android.telecom.TelecomManager
import android.view.inputmethod.InputMethodManager
import com.jobquest.cats.data.AllowRule
import com.jobquest.cats.data.AppDatabase
import com.jobquest.cats.data.SettingsStore
import com.jobquest.cats.net.Categories
import com.jobquest.cats.net.JqJson
import com.jobquest.cats.net.SyncRepository
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withContext

data class InstalledApp(val pkg: String, val label: String)

/**
 * Which apps a focus session lets through: the always-allowed essentials, plus job apps.
 * A job app is one whose JobQuest category is productive - taken from the laptop's
 * categories.yaml when it has been synced, the bundled copy otherwise - unless the user
 * switched it on or off themselves.
 */
class AllowListRepository(
    private val context: Context,
    private val db: AppDatabase,
    private val settings: SettingsStore,
    private val sync: SyncRepository,
) {
    private val dao = db.focus()

    fun observeRules(): Flow<List<AllowRule>> = dao.observeRules()

    suspend fun categories(): Categories = withContext(Dispatchers.IO) {
        db.cache().get("/api/categories")
            ?.let { runCatching { JqJson.decodeFromString(Categories.serializer(), it.json) }.getOrNull() }
            ?: context.assets.open("default_categories.json").bufferedReader().use {
                JqJson.decodeFromString(Categories.serializer(), it.readText())
            }
    }

    fun categoryOf(pkg: String, categories: Categories): String? =
        categories.overrides[pkg] ?: categories.android[pkg]

    fun isProductive(pkg: String, categories: Categories): Boolean =
        categoryOf(pkg, categories)?.let { it in categories.productive } == true

    suspend fun launcherApps(): List<InstalledApp> = withContext(Dispatchers.IO) {
        val pm = context.packageManager
        pm.queryIntentActivities(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER), 0)
            .map { InstalledApp(it.activityInfo.packageName, it.loadLabel(pm).toString()) }
            .distinctBy { it.pkg }
            .filter { it.pkg != context.packageName }
            .sortedBy { it.label.lowercase() }
    }

    suspend fun jobApps(): Set<String> {
        val categories = categories()
        val rules = dao.rules().associateBy { it.pkg }
        val candidates = launcherApps().map { it.pkg } + categories.android.keys + rules.keys
        return candidates.filter { rules[it]?.allowed ?: isProductive(it, categories) }.toSet()
    }

    suspend fun allowedPackages(): Set<String> =
        AlwaysAllowed.resolve(context, settings.browserAllowed.first()) + jobApps()

    suspend fun setAllowed(pkg: String, allowed: Boolean) {
        dao.upsertRule(AllowRule(pkg, allowed, System.currentTimeMillis()))
        // Keep the laptop's hour counting in step: an app switched on counts toward goals, one
        // switched off doesn't. Only a change in that sense is sent; the category can be refined
        // on the laptop's Activity page.
        val categories = categories()
        val productive = isProductive(pkg, categories)
        val category = when {
            allowed && !productive -> JOB_APP_CATEGORY
            !allowed && productive -> NOT_JOB_CATEGORY
            else -> return
        }
        sync.send(
            kind = "CATEGORY_OVERRIDE",
            dedupeKey = "category:$pkg",
            path = "/api/categories/android",
            body = """{"package":"$pkg","category":"$category"}""",
        )
    }

    private companion object {
        const val JOB_APP_CATEGORY = "admin"
        const val NOT_JOB_CATEGORY = "neutral"
    }
}

/** Apps that stay usable in any session: the phone has to remain a phone. */
object AlwaysAllowed {
    private val SYSTEM = setOf(
        "android",                                   // chooser, resolver and system dialogs
        "com.android.systemui",
        "com.android.permissioncontroller",
        "com.google.android.permissioncontroller",
        "com.android.emergency",
        "com.android.phone",
        "com.android.server.telecom",
        "com.android.incallui",
        "com.google.android.gms",                    // sign-in and account prompts
    )

    fun resolve(context: Context, browserAllowed: Boolean): Set<String> {
        val pm = context.packageManager
        val out = SYSTEM.toMutableSet()
        out += context.packageName
        // Real launchers only. Settings registers a boot-time FallbackHome at priority -1000,
        // which would otherwise make Settings - the way to switch the blocker off - always allowed.
        pm.queryIntentActivities(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME), 0)
            .filter { it.priority > FALLBACK_HOME_PRIORITY }
            .forEach { out += it.activityInfo.packageName }
        context.getSystemService(TelecomManager::class.java)?.defaultDialerPackage?.let { out += it }
        Telephony.Sms.getDefaultSmsPackage(context)?.let { out += it }       // one-time codes
        context.getSystemService(InputMethodManager::class.java)?.enabledInputMethodList
            ?.forEach { out += it.packageName }
        pm.resolveActivity(Intent(AlarmClock.ACTION_SHOW_ALARMS), 0)?.activityInfo?.packageName?.let { out += it }
        Settings.Secure.getString(context.contentResolver, "autofill_service")
            ?.let { ComponentName.unflattenFromString(it)?.packageName }
            ?.let { out += it }
        if (browserAllowed) {
            val web = Intent(Intent.ACTION_VIEW, Uri.parse("https://example.com"))
            pm.queryIntentActivities(web, PackageManager.MATCH_DEFAULT_ONLY)
                .forEach { out += it.activityInfo.packageName }
        }
        out -= NEVER_ALLOWED
        return out
    }

    private const val FALLBACK_HOME_PRIORITY = -1000

    /** Settings is where the blocker gets switched off, so it can't be an escape hatch. */
    private val NEVER_ALLOWED = setOf("com.android.settings")
}

package com.jobquest.cats.data

import android.content.Context
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map

private val Context.dataStore by preferencesDataStore(name = "settings")

/** Small key-value settings. Game and session state live in Room, not here. */
class SettingsStore(context: Context) {
    private val store = context.dataStore

    val serverUrl: Flow<String?> = store.data.map { it[SERVER_URL] }
    val token: Flow<String> = store.data.map { it[TOKEN] ?: "" }

    /** Job apps open links in the browser, so blocking it by default breaks them. */
    val browserAllowed: Flow<Boolean> = store.data.map { it[BROWSER_ALLOWED] ?: true }

    /** End of the newest usage slice the laptop has acknowledged. */
    val usageHwmMs: Flow<Long> = store.data.map { it[USAGE_HWM] ?: 0L }
    val lastUsageUploadMs: Flow<Long> = store.data.map { it[LAST_USAGE_UPLOAD] ?: 0L }
    val lastSyncError: Flow<String?> = store.data.map { it[LAST_SYNC_ERROR] }

    /** Highest job-radar alert id already shown as a notification. */
    val radarAlertHwm: Flow<Long> = store.data.map { it[RADAR_ALERT_HWM] ?: 0L }

    suspend fun savePairing(url: String, token: String) {
        val normalized = url.trimEnd('/')
        store.edit {
            // A different laptop hasn't seen any of this phone's usage; start its history afresh.
            if (it[SERVER_URL] != normalized) it.remove(USAGE_HWM)
            it[SERVER_URL] = normalized
            it[TOKEN] = token.trim()
        }
    }

    /** Same laptop, new address: keep the token and what it has already received. */
    suspend fun updateServerUrl(url: String) {
        store.edit { it[SERVER_URL] = url.trimEnd('/') }
    }

    suspend fun clearPairing() {
        store.edit {
            it.remove(SERVER_URL)
            it.remove(TOKEN)
        }
    }

    suspend fun setBrowserAllowed(allowed: Boolean) {
        store.edit { it[BROWSER_ALLOWED] = allowed }
    }

    suspend fun setUsageHwm(ms: Long) {
        store.edit { it[USAGE_HWM] = ms }
    }

    suspend fun setLastUsageUpload(ms: Long) {
        store.edit { it[LAST_USAGE_UPLOAD] = ms }
    }

    suspend fun setLastSyncError(message: String?) {
        store.edit { if (message == null) it.remove(LAST_SYNC_ERROR) else it[LAST_SYNC_ERROR] = message }
    }

    suspend fun setRadarAlertHwm(id: Long) {
        store.edit { it[RADAR_ALERT_HWM] = id }
    }

    private companion object {
        val SERVER_URL = stringPreferencesKey("server_url")
        val TOKEN = stringPreferencesKey("api_token")
        val BROWSER_ALLOWED = booleanPreferencesKey("browser_allowed")
        val USAGE_HWM = longPreferencesKey("usage_hwm_ms")
        val LAST_USAGE_UPLOAD = longPreferencesKey("last_usage_upload_ms")
        val LAST_SYNC_ERROR = stringPreferencesKey("last_sync_error")
        val RADAR_ALERT_HWM = longPreferencesKey("radar_alert_hwm")
    }
}

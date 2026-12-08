package com.jobquest.cats.net

import com.jobquest.cats.data.SettingsStore
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.util.concurrent.TimeUnit

class NotPairedException : IOException("Not paired with a laptop yet")
class UnauthorizedException : IOException("The laptop rejected the token")
class HttpStatusException(val code: Int, message: String) : IOException("HTTP $code: $message")

/** OkHttp rejected the address or token itself (a typo, or a stray character pasted in). */
class BadRequestSetupException(message: String) : IOException(message)

/**
 * Plain OkHttp rather than Retrofit: the base URL is whatever the user paired with and can
 * change at any time, and the dashboards want the raw body anyway so it can be cached.
 */
class JobQuestClient(private val settings: SettingsStore) {

    private val http = OkHttpClient.Builder()
        .connectTimeout(3, TimeUnit.SECONDS)
        .readTimeout(10, TimeUnit.SECONDS)
        .build()

    /** Short timeouts for probing many addresses while looking for the laptop. */
    private val probeHttp = http.newBuilder()
        .connectTimeout(400, TimeUnit.MILLISECONDS)
        .readTimeout(1500, TimeUnit.MILLISECONDS)
        .build()

    suspend fun get(path: String): String = send(path, null)

    suspend fun post(path: String, jsonBody: String = "{}"): String = send(path, jsonBody)

    private suspend fun send(path: String, jsonBody: String?): String {
        val base = settings.serverUrl.first() ?: throw NotPairedException()
        val token = settings.token.first()
        return withContext(Dispatchers.IO) { execute(http, base, token, path, jsonBody) }
    }

    /** Checks one candidate address. Returns the /api/devices body, or null if nothing answers. */
    suspend fun probe(base: String, token: String, quick: Boolean = false): String? =
        withContext(Dispatchers.IO) {
            try {
                execute(if (quick) probeHttp else http, base, token, "/api/devices", null)
            } catch (e: UnauthorizedException) {
                throw e
            } catch (e: BadRequestSetupException) {
                throw e
            } catch (e: IOException) {
                null
            }
        }

    private fun execute(
        client: OkHttpClient,
        base: String,
        token: String,
        path: String,
        jsonBody: String?,
    ): String {
        // OkHttp throws IllegalArgumentException, not IOException, for a malformed URL or a
        // header with a non-ASCII character; uncaught, that crashes whichever coroutine asked.
        val builder = try {
            Request.Builder().url(base.trim().trimEnd('/') + path)
        } catch (e: IllegalArgumentException) {
            throw BadRequestSetupException("That address isn't a valid URL")
        }
        val cleanToken = token.trim()
        if (cleanToken.isNotEmpty()) {
            try {
                builder.header("X-JobQuest-Token", cleanToken)
            } catch (e: IllegalArgumentException) {
                throw BadRequestSetupException("The token has a character that can't be sent - retype it rather than pasting")
            }
        }
        if (jsonBody != null) builder.post(jsonBody.toRequestBody(JSON))
        client.newCall(builder.build()).execute().use { res ->
            val body = res.body.string()
            when {
                res.code == 401 -> throw UnauthorizedException()
                !res.isSuccessful -> throw HttpStatusException(res.code, body.take(200))
            }
            return body
        }
    }

    private companion object {
        val JSON = "application/json".toMediaType()
    }
}

package com.jobquest.cats.net

import com.jobquest.cats.data.CacheDao
import com.jobquest.cats.data.CachedResponse
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.serialization.KSerializer
import java.io.IOException

sealed interface Remote<out T> {
    data object Loading : Remote<Nothing>

    /** [error] is set when this is cached data because the refresh just failed. */
    data class Ready<T>(val data: T, val fetchedAtMs: Long, val error: String? = null) : Remote<T>

    data class Failed(val error: String) : Remote<Nothing>
}

/** Cache-first reads of the laptop's dashboard endpoints. */
class HuntRepository(private val client: JobQuestClient, private val cache: CacheDao) {

    fun <T> stream(path: String, serializer: KSerializer<T>): Flow<Remote<T>> = flow {
        val cached = cache.get(path)?.let { entry ->
            runCatching { JqJson.decodeFromString(serializer, entry.json) to entry.fetchedAtMs }.getOrNull()
        }
        emit(cached?.let { Remote.Ready(it.first, it.second) } ?: Remote.Loading)
        try {
            val body = client.get(path)
            val data = JqJson.decodeFromString(serializer, body)
            val now = System.currentTimeMillis()
            cache.put(CachedResponse(path, body, now))
            emit(Remote.Ready(data, now))
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            val message = describe(e)
            emit(cached?.let { Remote.Ready(it.first, it.second, message) } ?: Remote.Failed(message))
        }
    }

    companion object {
        const val UNREACHABLE = "Laptop unreachable"

        fun describe(e: Throwable): String = when (e) {
            is NotPairedException -> "Not paired with a laptop"
            is UnauthorizedException -> "Token rejected - pair again"
            is HttpStatusException -> "Laptop returned ${e.code}"
            is IOException -> UNREACHABLE
            is kotlinx.serialization.SerializationException -> "Unexpected data from laptop"
            else -> e.message ?: e.javaClass.simpleName
        }
    }
}

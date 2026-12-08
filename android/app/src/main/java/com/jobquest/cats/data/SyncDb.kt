package com.jobquest.cats.data

import androidx.room.Dao
import androidx.room.Entity
import androidx.room.Index
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.PrimaryKey
import androidx.room.Query
import kotlinx.coroutines.flow.Flow

/**
 * A change waiting for the laptop. [dedupeKey] identifies *what* is being changed (a story's
 * status, one task, one session), so a newer change replaces an older queued one instead of
 * both being sent. Every queued request is safe to send more than once.
 */
@Entity(tableName = "outbox", indices = [Index(value = ["dedupeKey"], unique = true)])
data class OutboxEntry(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val kind: String,
    val dedupeKey: String,
    val path: String,
    val body: String,
    val createdAtMs: Long,
    val attempts: Int = 0,
    val lastError: String? = null,
)

@Dao
interface OutboxDao {
    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun put(entry: OutboxEntry)

    @Query("SELECT * FROM outbox ORDER BY createdAtMs, id")
    suspend fun all(): List<OutboxEntry>

    @Query("DELETE FROM outbox WHERE id = :id")
    suspend fun delete(id: Long)

    @Query("UPDATE outbox SET attempts = attempts + 1, lastError = :error WHERE id = :id")
    suspend fun failed(id: Long, error: String)

    @Query("SELECT COUNT(*) FROM outbox WHERE dedupeKey = :dedupeKey")
    suspend fun has(dedupeKey: String): Int

    @Query("SELECT COUNT(*) FROM outbox")
    fun observeCount(): Flow<Int>
}

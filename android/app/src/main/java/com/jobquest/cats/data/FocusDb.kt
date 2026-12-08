package com.jobquest.cats.data

import androidx.room.Dao
import androidx.room.Entity
import androidx.room.Index
import androidx.room.Insert
import androidx.room.PrimaryKey
import androidx.room.Query
import androidx.room.Update
import androidx.room.Upsert
import kotlinx.coroutines.flow.Flow

@Entity(tableName = "focus_session")
data class FocusSessionEntity(
    @PrimaryKey val id: String,
    val startedAtMs: Long,
    val plannedMinutes: Int,
    val endsAtMs: Long,
    val storyId: Int? = null,
    val storyKey: String? = null,
    val storyTitle: String? = null,
    val storyInProgress: Boolean = false,
    val state: String,
    val endedAtMs: Long? = null,
    val focusedSec: Long = 0,
    val distractedSec: Long = 0,
    val blockHits: Int = 0,
    val endReason: String? = null,
    /** Pomodoro plan, or both null for a session without breaks. */
    val breakWorkMinutes: Int? = null,
    val breakMinutes: Int? = null,
    /** False until the result card has been dismissed in the app. */
    val resultSeen: Boolean = false,
    val uploaded: Boolean = false,
)

@Entity(tableName = "focus_event", indices = [Index("sessionId")])
data class FocusEventEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val sessionId: String,
    val atMs: Long,
    val type: String,
    val pkg: String? = null,
)

/** The user's own decision about one app; absent means "use the category default". */
@Entity(tableName = "allow_rule")
data class AllowRule(
    @PrimaryKey val pkg: String,
    val allowed: Boolean,
    val updatedAtMs: Long,
)

@Dao
interface FocusDao {
    @Query("SELECT * FROM focus_session WHERE state = 'ACTIVE' ORDER BY startedAtMs DESC LIMIT 1")
    fun observeActive(): Flow<FocusSessionEntity?>

    @Query("SELECT * FROM focus_session WHERE state = 'ACTIVE' ORDER BY startedAtMs DESC LIMIT 1")
    suspend fun active(): FocusSessionEntity?

    @Query("SELECT * FROM focus_session WHERE state != 'ACTIVE' AND resultSeen = 0 ORDER BY endedAtMs DESC LIMIT 1")
    fun observeUnseenResult(): Flow<FocusSessionEntity?>

    @Query("SELECT * FROM focus_session WHERE state != 'ACTIVE' ORDER BY startedAtMs DESC LIMIT :limit")
    fun observeHistory(limit: Int): Flow<List<FocusSessionEntity>>

    @Insert
    suspend fun insert(session: FocusSessionEntity)

    @Update
    suspend fun update(session: FocusSessionEntity)

    @Query("UPDATE focus_session SET resultSeen = 1 WHERE id = :id")
    suspend fun markSeen(id: String)

    @Insert
    suspend fun insertEvent(event: FocusEventEntity)

    @Query("SELECT * FROM focus_event WHERE sessionId = :sessionId ORDER BY atMs")
    suspend fun events(sessionId: String): List<FocusEventEntity>

    @Query("SELECT * FROM focus_event WHERE sessionId = :sessionId ORDER BY atMs")
    fun observeEvents(sessionId: String): Flow<List<FocusEventEntity>>

    /** `uploaded` means handed to the outbox, which owns delivery from then on. */
    @Query("SELECT * FROM focus_session WHERE state != 'ACTIVE' AND uploaded = 0")
    suspend fun finishedNotQueued(): List<FocusSessionEntity>

    @Query("UPDATE focus_session SET uploaded = 1 WHERE id = :id")
    suspend fun markQueued(id: String)

    @Query("SELECT * FROM allow_rule")
    fun observeRules(): Flow<List<AllowRule>>

    @Query("SELECT * FROM allow_rule")
    suspend fun rules(): List<AllowRule>

    @Upsert
    suspend fun upsertRule(rule: AllowRule)
}

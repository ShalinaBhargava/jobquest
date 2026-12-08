package com.jobquest.cats.data

import android.content.Context
import androidx.room.AutoMigration
import androidx.room.Dao
import androidx.room.Database
import androidx.room.DeleteColumn
import androidx.room.DeleteTable
import androidx.room.migration.AutoMigrationSpec
import androidx.room.Entity
import androidx.room.PrimaryKey
import androidx.room.Query
import androidx.room.Room
import androidx.room.RoomDatabase
import androidx.room.Upsert

/**
 * The last good body of each laptop endpoint, stored raw. Dashboards render from here first,
 * so they still show something - labelled with its age - when the laptop is off or away.
 */
@Entity(tableName = "cached_response")
data class CachedResponse(
    @PrimaryKey val key: String,
    val json: String,
    val fetchedAtMs: Long,
)

@Dao
interface CacheDao {
    @Query("SELECT * FROM cached_response WHERE `key` = :key")
    suspend fun get(key: String): CachedResponse?

    @Upsert
    suspend fun put(entry: CachedResponse)
}

@DeleteTable.Entries(
    DeleteTable(tableName = "ledger"),
    DeleteTable(tableName = "owned_item"),
    DeleteTable(tableName = "placement"),
    DeleteTable(tableName = "room_progress"),
    DeleteTable(tableName = "owned_cat"),
    DeleteTable(tableName = "owned_costume"),
)
@DeleteColumn.Entries(
    DeleteColumn(tableName = "focus_session", columnName = "unravelledSec"),
    DeleteColumn(tableName = "focus_session", columnName = "rows"),
    DeleteColumn(tableName = "focus_session", columnName = "yarnAwarded"),
    DeleteColumn(tableName = "focus_session", columnName = "bonusYarn"),
    DeleteColumn(tableName = "focus_session", columnName = "unlocked"),
)
class DropGameTables : AutoMigrationSpec

@Database(
    entities = [
        CachedResponse::class,
        FocusSessionEntity::class,
        FocusEventEntity::class,
        AllowRule::class,
        OutboxEntry::class,
    ],
    version = 6,
    exportSchema = true,
    // 2 -> 3 adds the mansion tables and two session columns; 3 -> 4 adds the sync outbox;
    // 4 -> 5 adds the Pomodoro plan to sessions; 5 -> 6 removes the cat game (yarn, rooms, cats)
    // and the session columns that only it used. Focus history carries over through all of them.
    autoMigrations = [
        AutoMigration(from = 2, to = 3),
        AutoMigration(from = 3, to = 4),
        AutoMigration(from = 4, to = 5),
        AutoMigration(from = 5, to = 6, spec = DropGameTables::class),
    ],
)
abstract class AppDatabase : RoomDatabase() {
    abstract fun cache(): CacheDao
    abstract fun focus(): FocusDao
    abstract fun outbox(): OutboxDao

    companion object {
        fun build(context: Context): AppDatabase =
            Room.databaseBuilder(context, AppDatabase::class.java, "jobquest.db")
                // Version 1 held only the response cache, which refills itself on the next load.
                // From version 2 on the database holds yarn and history, so every later change
                // needs a real migration.
                .fallbackToDestructiveMigrationFrom(dropAllTables = true, 1)
                .build()
    }
}

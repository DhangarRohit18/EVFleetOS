package com.evfleetos.driver.data.local.dao

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import com.evfleetos.driver.data.local.entity.OutboxEventEntity
import kotlinx.coroutines.flow.Flow

@Dao
interface OutboxDao {
    @Query("SELECT * FROM outbox_events ORDER BY device_timestamp_millis DESC")
    fun observeAll(): Flow<List<OutboxEventEntity>>

    @Query("SELECT COUNT(*) FROM outbox_events WHERE sync_status IN ('PENDING', 'SYNCING')")
    fun observePendingCount(): Flow<Int>

    @Query("SELECT COUNT(*) FROM outbox_events WHERE sync_status = 'CONFLICT'")
    fun observeConflictCount(): Flow<Int>

    @Query(
        "SELECT * FROM outbox_events WHERE sync_status IN ('PENDING', 'SYNCING') " +
            "ORDER BY device_timestamp_millis ASC"
    )
    suspend fun getPendingChronological(): List<OutboxEventEntity>

    @Insert(onConflict = OnConflictStrategy.IGNORE)
    suspend fun insert(event: OutboxEventEntity)

    @Query("UPDATE outbox_events SET sync_status = :status WHERE idempotency_key IN (:keys)")
    suspend fun updateStatuses(keys: List<String>, status: String)

    @Query(
        "UPDATE outbox_events SET sync_status = 'SYNCED', conflict_detail = NULL " +
            "WHERE idempotency_key = :key"
    )
    suspend fun markSynced(key: String)

    @Query(
        "UPDATE outbox_events SET sync_status = 'CONFLICT', conflict_detail = :detail " +
            "WHERE idempotency_key = :key"
    )
    suspend fun markConflict(key: String, detail: String)

    @Query(
        "UPDATE outbox_events SET sync_status = 'PENDING', retry_count = retry_count + 1 " +
            "WHERE idempotency_key IN (:keys)"
    )
    suspend fun incrementRetryAndResetPending(keys: List<String>)
}

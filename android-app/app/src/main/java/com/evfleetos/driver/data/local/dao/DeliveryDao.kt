package com.evfleetos.driver.data.local.dao

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import androidx.room.Transaction
import com.evfleetos.driver.data.local.entity.CachedDeliveryEntity
import kotlinx.coroutines.flow.Flow

@Dao
interface DeliveryDao {
    @Query("SELECT * FROM cached_deliveries ORDER BY sort_order ASC, id ASC")
    fun observeDeliveries(): Flow<List<CachedDeliveryEntity>>

    @Query("SELECT * FROM cached_deliveries ORDER BY sort_order ASC, id ASC")
    suspend fun getDeliveries(): List<CachedDeliveryEntity>

    @Query("SELECT * FROM cached_deliveries WHERE id = :id")
    suspend fun getDeliveryById(id: Int): CachedDeliveryEntity?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertAll(items: List<CachedDeliveryEntity>)

    @Query("DELETE FROM cached_deliveries")
    suspend fun clearAll()

    @Transaction
    suspend fun replaceAll(items: List<CachedDeliveryEntity>) {
        clearAll()
        upsertAll(items)
    }

    @Query("UPDATE cached_deliveries SET local_stage = :stage WHERE id = :deliveryId")
    suspend fun updateLocalStage(deliveryId: Int, stage: String)

    @Query("UPDATE cached_deliveries SET has_conflict = 1, conflict_message = :message WHERE id = :deliveryId")
    suspend fun markConflict(deliveryId: Int, message: String)
}

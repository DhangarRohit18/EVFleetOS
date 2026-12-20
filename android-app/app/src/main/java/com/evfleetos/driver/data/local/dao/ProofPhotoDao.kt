package com.evfleetos.driver.data.local.dao

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import com.evfleetos.driver.data.local.entity.LocalProofPhotoEntity

@Dao
interface ProofPhotoDao {
    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun insert(photo: LocalProofPhotoEntity)

    @Query("SELECT * FROM local_proof_photos WHERE delivery_id = :deliveryId ORDER BY captured_at_millis DESC")
    suspend fun getByDelivery(deliveryId: Int): List<LocalProofPhotoEntity>
}

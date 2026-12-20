package com.evfleetos.driver.data.local.dao

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import androidx.room.Transaction
import com.evfleetos.driver.data.local.entity.CachedStationEntity
import kotlinx.coroutines.flow.Flow

@Dao
interface StationDao {
    @Query("SELECT * FROM cached_stations ORDER BY id ASC")
    fun observeStations(): Flow<List<CachedStationEntity>>

    @Query("SELECT * FROM cached_stations ORDER BY id ASC")
    suspend fun getStations(): List<CachedStationEntity>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertAll(items: List<CachedStationEntity>)

    @Query("DELETE FROM cached_stations")
    suspend fun clearAll()

    @Transaction
    suspend fun replaceAll(items: List<CachedStationEntity>) {
        clearAll()
        upsertAll(items)
    }
}

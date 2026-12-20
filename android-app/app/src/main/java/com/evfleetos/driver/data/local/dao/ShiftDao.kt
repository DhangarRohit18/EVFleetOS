package com.evfleetos.driver.data.local.dao

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import com.evfleetos.driver.data.local.entity.CachedShiftEntity
import kotlinx.coroutines.flow.Flow

@Dao
interface ShiftDao {
    @Query("SELECT * FROM cached_shift WHERE id = 1")
    fun observeShift(): Flow<CachedShiftEntity?>

    @Query("SELECT * FROM cached_shift WHERE id = 1")
    suspend fun getShift(): CachedShiftEntity?

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertShift(shift: CachedShiftEntity)

    @Query("UPDATE cached_shift SET current_soc_pct = :soc, estimated_soc_pct = :soc WHERE id = 1")
    suspend fun updateCurrentAndEstimatedSoc(soc: Double)

    @Query("UPDATE cached_shift SET estimated_soc_pct = :estSoc WHERE id = 1")
    suspend fun updateEstimatedSoc(estSoc: Double)

    @Query("UPDATE cached_shift SET last_lat = :lat, last_lng = :lng WHERE id = 1")
    suspend fun updateLastCoordinates(lat: Double, lng: Double)

    @Query("UPDATE cached_shift SET vehicle_qr_verified = :verified WHERE id = 1")
    suspend fun setVehicleQrVerified(verified: Boolean)

    @Query(
        "UPDATE cached_shift SET active_station_id = :stationId, active_bay_port = :port, " +
            "active_target_soc_pct = :targetSoc, active_max_kw = :maxKw WHERE id = 1"
    )
    suspend fun updateChargingSession(
        stationId: String?,
        port: Int?,
        targetSoc: Double?,
        maxKw: Double?,
    )

    @Query("DELETE FROM cached_shift")
    suspend fun clear()
}

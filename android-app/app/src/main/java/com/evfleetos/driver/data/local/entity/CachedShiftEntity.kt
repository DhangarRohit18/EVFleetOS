package com.evfleetos.driver.data.local.entity

import androidx.room.ColumnInfo
import androidx.room.Entity
import androidx.room.PrimaryKey

@Entity(tableName = "cached_shift")
data class CachedShiftEntity(
    @PrimaryKey val id: Int = 1,
    @ColumnInfo(name = "driver_id") val driverId: Int,
    @ColumnInfo(name = "driver_name") val driverName: String,
    @ColumnInfo(name = "driver_email") val driverEmail: String,
    @ColumnInfo(name = "driver_phone") val driverPhone: String?,
    @ColumnInfo(name = "role") val role: String,
    @ColumnInfo(name = "vehicle_id") val vehicleId: Int,
    @ColumnInfo(name = "vehicle_qr_id") val vehicleQrId: String,
    @ColumnInfo(name = "reg_number") val regNumber: String,
    @ColumnInfo(name = "vehicle_model") val vehicleModel: String,
    @ColumnInfo(name = "battery_capacity_kwh") val batteryCapacityKwh: Double,
    @ColumnInfo(name = "current_soc_pct") val currentSocPct: Double,
    @ColumnInfo(name = "estimated_soc_pct") val estimatedSocPct: Double,
    @ColumnInfo(name = "soh_pct") val sohPct: Double,
    @ColumnInfo(name = "base_wh_per_km") val baseWhPerKm: Double,
    @ColumnInfo(name = "min_reserve_soc_pct") val minReserveSocPct: Double,
    @ColumnInfo(name = "max_payload_kg") val maxPayloadKg: Double,
    @ColumnInfo(name = "max_ac_kw") val maxAcKw: Double,
    @ColumnInfo(name = "max_dc_kw") val maxDcKw: Double,
    @ColumnInfo(name = "ed25519_public_key_b64") val ed25519PublicKeyB64: String,
    @ColumnInfo(name = "vehicle_qr_verified") val vehicleQrVerified: Boolean,
    @ColumnInfo(name = "active_station_id") val activeStationId: String?,
    @ColumnInfo(name = "active_bay_port") val activeBayPort: Int?,
    @ColumnInfo(name = "active_target_soc_pct") val activeTargetSocPct: Double?,
    @ColumnInfo(name = "active_max_kw") val activeMaxKw: Double?,
    @ColumnInfo(name = "last_lat") val lastLat: Double,
    @ColumnInfo(name = "last_lng") val lastLng: Double,
    @ColumnInfo(name = "shift_synced_at_millis") val shiftSyncedAtMillis: Long,
    @ColumnInfo(name = "shift_expires_at_millis") val shiftExpiresAtMillis: Long,
)

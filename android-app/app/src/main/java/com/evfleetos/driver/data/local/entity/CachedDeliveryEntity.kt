package com.evfleetos.driver.data.local.entity

import androidx.room.ColumnInfo
import androidx.room.Entity
import androidx.room.PrimaryKey

@Entity(tableName = "cached_deliveries")
data class CachedDeliveryEntity(
    @PrimaryKey val id: Int,
    @ColumnInfo(name = "order_code") val orderCode: String,
    @ColumnInfo(name = "pickup_address") val pickupAddress: String,
    @ColumnInfo(name = "pickup_lat") val pickupLat: Double,
    @ColumnInfo(name = "pickup_lng") val pickupLng: Double,
    @ColumnInfo(name = "drop_address") val dropAddress: String,
    @ColumnInfo(name = "drop_lat") val dropLat: Double,
    @ColumnInfo(name = "drop_lng") val dropLng: Double,
    @ColumnInfo(name = "distance_km") val distanceKm: Double,
    @ColumnInfo(name = "est_duration_min") val estDurationMin: Double,
    @ColumnInfo(name = "elevation_gain_m") val elevationGainM: Double,
    @ColumnInfo(name = "payload_kg") val payloadKg: Double,
    @ColumnInfo(name = "window_start_iso") val windowStartIso: String,
    @ColumnInfo(name = "window_end_iso") val windowEndIso: String,
    @ColumnInfo(name = "priority") val priority: String,
    @ColumnInfo(name = "local_stage") val localStage: String, // ASSIGNED | ACCEPTED | IN_PROGRESS | ARRIVED | COMPLETED | DELAYED
    @ColumnInfo(name = "polyline_json") val polylineJson: String,
    @ColumnInfo(name = "assigned_vehicle_id") val assignedVehicleId: Int?,
    @ColumnInfo(name = "has_conflict") val hasConflict: Boolean = false,
    @ColumnInfo(name = "conflict_message") val conflictMessage: String? = null,
    @ColumnInfo(name = "sort_order") val sortOrder: Int = 0,
)

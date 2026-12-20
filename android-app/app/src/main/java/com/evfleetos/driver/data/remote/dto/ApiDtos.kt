package com.evfleetos.driver.data.remote.dto

import com.google.gson.annotations.SerializedName

data class LoginRequestDto(
    val email: String,
    val password: String,
)

data class UserDto(
    val id: Int,
    val name: String,
    val email: String,
    val role: String,
    val phone: String?,
)

data class LoginResponseDto(
    @SerializedName("access_token") val accessToken: String,
    @SerializedName("token_type") val tokenType: String,
    @SerializedName("expires_in") val expiresIn: Int,
    val user: UserDto,
    @SerializedName("ed25519_public_key") val ed25519PublicKey: String,
    @SerializedName("ed25519_key_status") val ed25519KeyStatus: String,
)

data class PublicKeyResponseDto(
    val algorithm: String,
    @SerializedName("key_format") val keyFormat: String,
    @SerializedName("public_key_b64") val publicKeyB64: String,
)

data class VehicleDto(
    val id: Int,
    @SerializedName("reg_number") val regNumber: String,
    val model: String,
    @SerializedName("battery_capacity_kwh") val batteryCapacityKwh: Double,
    @SerializedName("current_soc_pct") val currentSocPct: Double,
    @SerializedName("soh_pct") val sohPct: Double,
    @SerializedName("base_wh_per_km") val baseWhPerKm: Double,
    @SerializedName("min_reserve_soc_pct") val minReserveSocPct: Double,
    @SerializedName("max_payload_kg") val maxPayloadKg: Double,
    @SerializedName("max_ac_kw") val maxAcKw: Double,
    @SerializedName("max_dc_kw") val maxDcKw: Double,
    val status: String,
    @SerializedName("last_lat") val lastLat: Double?,
    @SerializedName("last_lng") val lastLng: Double?,
    @SerializedName("assigned_driver_id") val assignedDriverId: Int?,
)

data class DeliveryDto(
    val id: Int,
    @SerializedName("order_code") val orderCode: String,
    @SerializedName("pickup_address") val pickupAddress: String,
    @SerializedName("pickup_lat") val pickupLat: Double,
    @SerializedName("pickup_lng") val pickupLng: Double,
    @SerializedName("drop_address") val dropAddress: String,
    @SerializedName("drop_lat") val dropLat: Double,
    @SerializedName("drop_lng") val dropLng: Double,
    @SerializedName("distance_km") val distanceKm: Double,
    @SerializedName("est_duration_min") val estDurationMin: Double,
    @SerializedName("elevation_gain_m") val elevationGainM: Double,
    @SerializedName("payload_kg") val payloadKg: Double,
    @SerializedName("window_start") val windowStart: String,
    @SerializedName("window_end") val windowEnd: String,
    val priority: String,
    val status: String,
    @SerializedName("assigned_vehicle_id") val assignedVehicleId: Int?,
    @SerializedName("assigned_driver_id") val assignedDriverId: Int?,
)

data class StationDto(
    val id: Int,
    val name: String,
    val address: String,
    val lat: Double,
    val lng: Double,
    @SerializedName("total_ports") val totalPorts: Int,
    @SerializedName("available_ports") val availablePorts: Int,
    @SerializedName("charger_type") val chargerType: String,
    @SerializedName("max_power_kw") val maxPowerKw: Double,
    @SerializedName("site_grid_cap_kw") val siteGridCapKw: Double,
    @SerializedName("tariff_schedule_json") val tariffScheduleJson: Map<String, Any?>,
    val status: String,
)

data class RouteMatrixDto(
    @SerializedName("origin_id") val originId: String,
    @SerializedName("dest_id") val destId: String,
    @SerializedName("distance_km") val distanceKm: Double,
    @SerializedName("duration_min") val durationMin: Double,
    @SerializedName("elevation_gain_m") val elevationGainM: Double,
    @SerializedName("polyline_json") val polylineJson: List<List<Double>>,
)

data class SyncEventItemDto(
    @SerializedName("idempotency_key") val idempotencyKey: String,
    @SerializedName("event_type") val eventType: String,
    @SerializedName("vehicle_id") val vehicleId: Int?,
    @SerializedName("driver_id") val driverId: Int?,
    @SerializedName("delivery_id") val deliveryId: Int?,
    @SerializedName("payload_json") val payloadJson: Map<String, Any?>,
    @SerializedName("device_timestamp") val deviceTimestamp: String,
)

data class OfflineSyncBatchRequestDto(
    val events: List<SyncEventItemDto>,
)

data class OfflineSyncEventResultDto(
    @SerializedName("idempotency_key") val idempotencyKey: String,
    @SerializedName("event_type") val eventType: String,
    @SerializedName("sync_status") val syncStatus: String,
    val detail: String,
    @SerializedName("alert_id") val alertId: Int?,
)

data class OfflineSyncBatchResponseDto(
    @SerializedName("processed_count") val processedCount: Int,
    @SerializedName("applied_count") val appliedCount: Int,
    @SerializedName("duplicate_ignored_count") val duplicateIgnoredCount: Int,
    @SerializedName("conflict_count") val conflictCount: Int,
    val results: List<OfflineSyncEventResultDto>,
)

data class TelemetryPingRequestDto(
    @SerializedName("vehicle_id") val vehicleId: Int,
    val lat: Double,
    val lng: Double,
    @SerializedName("current_soc_pct") val currentSocPct: Double?,
    @SerializedName("data_source") val dataSource: String = "DEVICE",
    @SerializedName("idempotency_key") val idempotencyKey: String,
)

package com.evfleetos.driver.data.local.entity

import androidx.room.ColumnInfo
import androidx.room.Entity
import androidx.room.PrimaryKey

@Entity(tableName = "outbox_events")
data class OutboxEventEntity(
    @PrimaryKey
    @ColumnInfo(name = "idempotency_key")
    val idempotencyKey: String,
    @ColumnInfo(name = "event_type") val eventType: String,
    @ColumnInfo(name = "vehicle_id") val vehicleId: Int?,
    @ColumnInfo(name = "driver_id") val driverId: Int?,
    @ColumnInfo(name = "delivery_id") val deliveryId: Int?,
    @ColumnInfo(name = "payload_json") val payloadJson: String,
    @ColumnInfo(name = "qr_signature") val qrSignature: String?,
    @ColumnInfo(name = "device_timestamp_iso") val deviceTimestampIso: String,
    @ColumnInfo(name = "device_timestamp_millis") val deviceTimestampMillis: Long,
    @ColumnInfo(name = "retry_count") val retryCount: Int = 0,
    @ColumnInfo(name = "sync_status") val syncStatus: String = STATUS_PENDING,
    @ColumnInfo(name = "conflict_detail") val conflictDetail: String? = null,
) {
    companion object {
        const val STATUS_PENDING = "PENDING"
        const val STATUS_SYNCING = "SYNCING"
        const val STATUS_SYNCED = "SYNCED"
        const val STATUS_CONFLICT = "CONFLICT"
    }
}

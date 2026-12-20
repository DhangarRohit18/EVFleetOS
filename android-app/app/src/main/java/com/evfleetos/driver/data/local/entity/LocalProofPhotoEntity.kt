package com.evfleetos.driver.data.local.entity

import androidx.room.ColumnInfo
import androidx.room.Entity
import androidx.room.PrimaryKey

@Entity(tableName = "local_proof_photos")
data class LocalProofPhotoEntity(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    @ColumnInfo(name = "delivery_id") val deliveryId: Int,
    @ColumnInfo(name = "file_path") val filePath: String,
    @ColumnInfo(name = "recipient_note") val recipientNote: String,
    @ColumnInfo(name = "captured_at_millis") val capturedAtMillis: Long,
)

package com.evfleetos.driver.data.local

import android.content.Context
import androidx.room.Database
import androidx.room.Room
import androidx.room.RoomDatabase
import com.evfleetos.driver.data.local.dao.DeliveryDao
import com.evfleetos.driver.data.local.dao.OutboxDao
import com.evfleetos.driver.data.local.dao.ProofPhotoDao
import com.evfleetos.driver.data.local.dao.ShiftDao
import com.evfleetos.driver.data.local.dao.StationDao
import com.evfleetos.driver.data.local.entity.CachedDeliveryEntity
import com.evfleetos.driver.data.local.entity.CachedShiftEntity
import com.evfleetos.driver.data.local.entity.CachedStationEntity
import com.evfleetos.driver.data.local.entity.LocalProofPhotoEntity
import com.evfleetos.driver.data.local.entity.OutboxEventEntity

@Database(
    entities = [
        CachedShiftEntity::class,
        CachedDeliveryEntity::class,
        CachedStationEntity::class,
        OutboxEventEntity::class,
        LocalProofPhotoEntity::class,
    ],
    version = 1,
    exportSchema = false,
)
abstract class AppDatabase : RoomDatabase() {
    abstract fun shiftDao(): ShiftDao
    abstract fun deliveryDao(): DeliveryDao
    abstract fun stationDao(): StationDao
    abstract fun outboxDao(): OutboxDao
    abstract fun proofPhotoDao(): ProofPhotoDao

    companion object {
        @Volatile
        private var INSTANCE: AppDatabase? = null

        fun getInstance(context: Context): AppDatabase {
            return INSTANCE ?: synchronized(this) {
                INSTANCE ?: Room.databaseBuilder(
                    context.applicationContext,
                    AppDatabase::class.java,
                    "evfleetos_driver.db",
                ).build().also { INSTANCE = it }
            }
        }
    }
}

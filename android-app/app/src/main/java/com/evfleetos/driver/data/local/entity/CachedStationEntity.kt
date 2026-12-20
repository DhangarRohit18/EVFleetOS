package com.evfleetos.driver.data.local.entity

import androidx.room.ColumnInfo
import androidx.room.Entity
import androidx.room.PrimaryKey

@Entity(tableName = "cached_stations")
data class CachedStationEntity(
    @PrimaryKey val id: Int,
    @ColumnInfo(name = "station_code") val stationCode: String,
    @ColumnInfo(name = "name") val name: String,
    @ColumnInfo(name = "address") val address: String,
    @ColumnInfo(name = "lat") val lat: Double,
    @ColumnInfo(name = "lng") val lng: Double,
    @ColumnInfo(name = "total_ports") val totalPorts: Int,
    @ColumnInfo(name = "available_ports") val availablePorts: Int,
    @ColumnInfo(name = "charger_type") val chargerType: String,
    @ColumnInfo(name = "max_power_kw") val maxPowerKw: Double,
    @ColumnInfo(name = "site_grid_cap_kw") val siteGridCapKw: Double,
    @ColumnInfo(name = "tariff_summary") val tariffSummary: String,
    @ColumnInfo(name = "status") val status: String,
)

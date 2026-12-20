package com.evfleetos.driver.domain

import com.evfleetos.driver.data.local.entity.CachedDeliveryEntity
import com.evfleetos.driver.data.local.entity.CachedShiftEntity
import com.evfleetos.driver.data.local.entity.CachedStationEntity
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.sin
import kotlin.math.sqrt

data class RangeGuardAssessment(
    val currentSocPct: Double,
    val projectedEndSocPct: Double,
    val pendingKwh: Double,
    val minReserveSocPct: Double,
    val belowReserveRisk: Boolean,
    val nearestStationName: String?,
    val nearestStationDistanceKm: Double?,
    val nearestStationType: String?,
    val nearestStationMaxKw: Double?,
    val showEmergencySms: Boolean,
    val primaryAlertOrderCode: String?,
)

/**
 * Pure on-device energy and safe-range guard operating strictly on cached Room data in Airplane Mode.
 */
object BatteryRangeGuard {
    private const val LOAD_FACTOR = 0.25
    private const val GRADE_FACTOR = 1.8
    private const val ROAD_TORTUOSITY = 1.32

    fun haversineKm(lat1: Double, lng1: Double, lat2: Double, lng2: Double): Double {
        val r = 6371.0
        val p1 = Math.toRadians(lat1)
        val p2 = Math.toRadians(lat2)
        val dp = Math.toRadians(lat2 - lat1)
        val dl = Math.toRadians(lng2 - lng1)
        val a = sin(dp / 2) * sin(dp / 2) + cos(p1) * cos(p2) * sin(dl / 2) * sin(dl / 2)
        return 2.0 * r * atan2(sqrt(a), sqrt(1.0 - a))
    }

    fun computeTripEnergyKwh(
        distanceKm: Double,
        baseWhPerKm: Double,
        sohPct: Double,
        payloadKg: Double,
        maxPayloadKg: Double,
        elevationGainM: Double,
    ): Double {
        if (distanceKm <= 0.0) return 0.0
        val payloadRatio = max(0.0, payloadKg / max(maxPayloadKg, 1.0))
        val gradeWhPerKm = GRADE_FACTOR * (max(0.0, elevationGainM) / max(distanceKm, 1.0))
        val nominalWhPerKm = baseWhPerKm * (1.0 + LOAD_FACTOR * payloadRatio) + gradeWhPerKm
        val sohFactor = 100.0 / sohPct.coerceIn(50.0, 100.0)
        return (distanceKm * nominalWhPerKm * sohFactor) / 1000.0
    }

    fun estimateRemainingRangeKm(shift: CachedShiftEntity): Double {
        val usableKwh = max(0.0, (shift.estimatedSocPct / 100.0) * shift.batteryCapacityKwh)
        val effWhPerKm = shift.baseWhPerKm * (100.0 / shift.sohPct.coerceIn(50.0, 100.0))
        val km = (usableKwh * 1000.0) / max(effWhPerKm, 1.0)
        return (km * 10.0).toInt() / 10.0
    }

    fun assess(
        shift: CachedShiftEntity,
        deliveries: List<CachedDeliveryEntity>,
        stations: List<CachedStationEntity>,
    ): RangeGuardAssessment {
        val remaining = deliveries.filter {
            it.localStage != "COMPLETED" && it.localStage != "DELAYED"
        }
        var totalPendingKwh = 0.0
        var refLat = shift.lastLat
        var refLng = shift.lastLng

        for (d in remaining) {
            totalPendingKwh += computeTripEnergyKwh(
                distanceKm = d.distanceKm,
                baseWhPerKm = shift.baseWhPerKm,
                sohPct = shift.sohPct,
                payloadKg = d.payloadKg,
                maxPayloadKg = shift.maxPayloadKg,
                elevationGainM = d.elevationGainM,
            )
            refLat = d.dropLat
            refLng = d.dropLng
        }

        val socDrop = (totalPendingKwh / max(shift.batteryCapacityKwh, 0.1)) * 100.0
        val projectedEnd = (shift.estimatedSocPct - socDrop).coerceAtLeast(0.0)
        val belowReserve = remaining.isNotEmpty() && projectedEnd < shift.minReserveSocPct

        var nearest: CachedStationEntity? = null
        var nearestDistKm: Double? = null
        for (stn in stations) {
            val estRoadKm = haversineKm(refLat, refLng, stn.lat, stn.lng) * ROAD_TORTUOSITY
            if (nearestDistKm == null || estRoadKm < nearestDistKm) {
                nearest = stn
                nearestDistKm = estRoadKm
            }
        }

        val hasDelayed = deliveries.any { it.localStage == "DELAYED" }
        val activeOrFirst = deliveries.firstOrNull {
            it.localStage in listOf("IN_PROGRESS", "ARRIVED", "DELAYED", "ACCEPTED", "ASSIGNED")
        }

        return RangeGuardAssessment(
            currentSocPct = shift.estimatedSocPct,
            projectedEndSocPct = (projectedEnd * 10.0).toInt() / 10.0,
            pendingKwh = (totalPendingKwh * 100.0).toInt() / 100.0,
            minReserveSocPct = shift.minReserveSocPct,
            belowReserveRisk = belowReserve,
            nearestStationName = nearest?.name,
            nearestStationDistanceKm = nearestDistKm?.let { (it * 10.0).toInt() / 10.0 },
            nearestStationType = nearest?.chargerType,
            nearestStationMaxKw = nearest?.maxPowerKw,
            showEmergencySms = shift.estimatedSocPct < 20.0 || hasDelayed,
            primaryAlertOrderCode = activeOrFirst?.orderCode,
        )
    }

    fun buildEmergencySmsBody(
        vehicleQrId: String,
        socPct: Double,
        deliveryCode: String?,
        isDelayed: Boolean,
    ): String {
        val socInt = socPct.toInt().coerceIn(0, 100)
        val delToken = deliveryCode?.takeIf { it.isNotBlank() } ?: "DEL-NONE"
        val statusTag = if (isDelayed) "DELAY" else "LOWBAT"
        return "EVF|$vehicleQrId|SOC$socInt|$delToken|$statusTag"
    }
}

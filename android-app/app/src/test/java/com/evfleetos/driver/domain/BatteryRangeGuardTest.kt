package com.evfleetos.driver.domain

import com.evfleetos.driver.data.local.entity.CachedDeliveryEntity
import com.evfleetos.driver.data.local.entity.CachedShiftEntity
import com.evfleetos.driver.data.local.entity.CachedStationEntity
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class BatteryRangeGuardTest {

    private fun sampleShift(soc: Double): CachedShiftEntity = CachedShiftEntity(
        id = 1,
        driverId = 3,
        driverName = "Arjun Gowda",
        driverEmail = "arjun.driver@evfleetos.in",
        driverPhone = "+919845000201",
        role = "DRIVER",
        vehicleId = 1,
        vehicleQrId = "EV-01",
        regNumber = "KA-01-EV-1001",
        vehicleModel = "Tata Ace EV",
        batteryCapacityKwh = 21.3,
        currentSocPct = soc,
        estimatedSocPct = soc,
        sohPct = 95.0,
        baseWhPerKm = 145.0,
        minReserveSocPct = 15.0,
        maxPayloadKg = 600.0,
        maxAcKw = 3.3,
        maxDcKw = 22.0,
        ed25519PublicKeyB64 = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
        vehicleQrVerified = true,
        activeStationId = null,
        activeBayPort = null,
        activeTargetSocPct = null,
        activeMaxKw = null,
        lastLat = 12.9352,
        lastLng = 77.6245,
        shiftSyncedAtMillis = 0L,
        shiftExpiresAtMillis = 0L,
    )

    @Test
    fun lowProjectedSocTriggersNearestChargerRecommendationAndSmsFallback() {
        val shift = sampleShift(soc = 18.0)
        val pendingDelivery = CachedDeliveryEntity(
            id = 14,
            orderCode = "ORD-2026-014",
            pickupAddress = "Koramangala",
            pickupLat = 12.9352,
            pickupLng = 77.6245,
            dropAddress = "Whitefield",
            dropLat = 12.9698,
            dropLng = 77.7500,
            distanceKm = 22.0,
            estDurationMin = 50.0,
            elevationGainM = 80.0,
            payloadKg = 450.0,
            windowStartIso = "",
            windowEndIso = "",
            priority = "URGENT",
            localStage = "IN_PROGRESS",
            polylineJson = "[]",
            assignedVehicleId = 1,
        )
        val stations = listOf(
            CachedStationEntity(
                id = 1,
                stationCode = "CS-DEPOT",
                name = "Koramangala Depot AC Hub",
                address = "Depot",
                lat = 12.9352,
                lng = 77.6245,
                totalPorts = 8,
                availablePorts = 7,
                chargerType = "AC",
                maxPowerKw = 22.0,
                siteGridCapKw = 88.0,
                tariffSummary = "OFF_PEAK: ₹5.5/kWh",
                status = "ONLINE",
            ),
            CachedStationEntity(
                id = 2,
                stationCode = "CS-02",
                name = "Whitefield Express DC Plaza",
                address = "ITPL",
                lat = 12.9698,
                lng = 77.7500,
                totalPorts = 4,
                availablePorts = 4,
                chargerType = "DC",
                maxPowerKw = 60.0,
                siteGridCapKw = 180.0,
                tariffSummary = "STANDARD: ₹15.4/kWh",
                status = "ONLINE",
            ),
        )

        val assessment = BatteryRangeGuard.assess(shift, listOf(pendingDelivery), stations)
        assertTrue(assessment.belowReserveRisk)
        assertTrue(assessment.projectedEndSocPct < 15.0)
        assertEquals("Whitefield Express DC Plaza", assessment.nearestStationName)
        assertTrue(assessment.showEmergencySms)

        val sms = BatteryRangeGuard.buildEmergencySmsBody(
            vehicleQrId = shift.vehicleQrId,
            socPct = shift.estimatedSocPct,
            deliveryCode = assessment.primaryAlertOrderCode,
            isDelayed = true,
        )
        assertEquals("EVF|EV-01|SOC18|ORD-2026-014|DELAY", sms)
    }
}

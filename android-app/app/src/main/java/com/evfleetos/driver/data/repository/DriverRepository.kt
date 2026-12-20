package com.evfleetos.driver.data.repository

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import com.evfleetos.driver.crypto.Ed25519QrVerifier
import com.evfleetos.driver.crypto.QrVerifyResult
import com.evfleetos.driver.data.local.AppDatabase
import com.evfleetos.driver.data.local.entity.CachedDeliveryEntity
import com.evfleetos.driver.data.local.entity.CachedShiftEntity
import com.evfleetos.driver.data.local.entity.CachedStationEntity
import com.evfleetos.driver.data.local.entity.LocalProofPhotoEntity
import com.evfleetos.driver.data.local.entity.OutboxEventEntity
import com.evfleetos.driver.data.prefs.SessionPrefs
import com.evfleetos.driver.data.remote.RetrofitClient
import com.evfleetos.driver.data.remote.dto.LoginRequestDto
import com.evfleetos.driver.data.remote.dto.OfflineSyncBatchRequestDto
import com.evfleetos.driver.data.remote.dto.SyncEventItemDto
import com.evfleetos.driver.data.remote.dto.TelemetryPingRequestDto
import com.evfleetos.driver.domain.BatteryRangeGuard
import com.evfleetos.driver.worker.OutboxSyncWorker
import com.google.gson.Gson
import com.google.gson.reflect.TypeToken
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.withContext
import java.time.Instant
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.util.UUID
import java.util.concurrent.TimeUnit

data class SyncOutcome(
    val syncedCount: Int,
    val conflictCount: Int,
    val errorMessage: String? = null,
)

class DriverRepository(private val context: Context) {
    private val db = AppDatabase.getInstance(context)
    private val prefs = SessionPrefs(context)
    private val gson = Gson()

    val shiftFlow: Flow<CachedShiftEntity?> = db.shiftDao().observeShift()
    val deliveriesFlow: Flow<List<CachedDeliveryEntity>> = db.deliveryDao().observeDeliveries()
    val stationsFlow: Flow<List<CachedStationEntity>> = db.stationDao().observeStations()
    val outboxFlow: Flow<List<OutboxEventEntity>> = db.outboxDao().observeAll()
    val pendingCountFlow: Flow<Int> = db.outboxDao().observePendingCount()
    val conflictCountFlow: Flow<Int> = db.outboxDao().observeConflictCount()

    suspend fun getCachedShift(): CachedShiftEntity? = db.shiftDao().getShift()

    suspend fun loginAndSyncShift(email: String, password: String, baseUrl: String): CachedShiftEntity {
        return withContext(Dispatchers.IO) {
            prefs.setBaseUrl(baseUrl.trim())
            val api = RetrofitClient.create(prefs)
            val login = api.login(LoginRequestDto(email = email.trim(), password = password))
            prefs.saveSession(
                token = login.accessToken,
                driverId = login.user.id,
                driverEmail = login.user.email,
                baseUrl = baseUrl.trim(),
            )
            syncShiftFromServer(
                initialPublicKey = login.ed25519PublicKey,
                driverName = login.user.name,
                driverPhone = login.user.phone,
                driverRole = login.user.role,
            )
        }
    }

    suspend fun syncShiftFromServer(
        initialPublicKey: String? = null,
        driverName: String? = null,
        driverPhone: String? = null,
        driverRole: String? = null,
    ): CachedShiftEntity = withContext(Dispatchers.IO) {
        // Flush any pending offline mutations first so server state reflects driver progress
        if (db.outboxDao().getPendingChronological().isNotEmpty()) {
            flushOutboxNow()
        }

        val api = RetrofitClient.create(prefs)
        val driverId = prefs.getDriverId()
        val existingShift = db.shiftDao().getShift()

        val pubKey = initialPublicKey
            ?: runCatching { api.getPublicKey().publicKeyB64 }.getOrNull()
            ?: existingShift?.ed25519PublicKeyB64
            ?: ""

        val vehicles = api.getVehicles()
        val deliveries = api.getDeliveries(driverId)
        val stations = api.getStations()
        val routeMatrix = runCatching { api.getCachedRouteMatrix(300) }.getOrElse { emptyList() }

        val matrixByPair = routeMatrix.associateBy { "${it.originId}__${it.destId}" }

        // Resolve assigned vehicle for this driver (or first delivery's vehicle, or pool vehicle)
        val assignedVeh = vehicles.firstOrNull { it.assignedDriverId == driverId }
            ?: deliveries.firstNotNullOfOrNull { d ->
                vehicles.firstOrNull { it.id == d.assignedVehicleId }
            }
            ?: vehicles.first()

        val nowMs = System.currentTimeMillis()
        val shift = CachedShiftEntity(
            id = 1,
            driverId = driverId,
            driverName = driverName ?: existingShift?.driverName ?: prefs.getEmail(),
            driverEmail = prefs.getEmail(),
            driverPhone = driverPhone ?: existingShift?.driverPhone,
            role = driverRole ?: existingShift?.role ?: "DRIVER",
            vehicleId = assignedVeh.id,
            vehicleQrId = String.format("EV-%02d", assignedVeh.id),
            regNumber = assignedVeh.regNumber,
            vehicleModel = assignedVeh.model,
            batteryCapacityKwh = assignedVeh.batteryCapacityKwh,
            currentSocPct = assignedVeh.currentSocPct,
            estimatedSocPct = assignedVeh.currentSocPct,
            sohPct = assignedVeh.sohPct,
            baseWhPerKm = assignedVeh.baseWhPerKm,
            minReserveSocPct = assignedVeh.minReserveSocPct,
            maxPayloadKg = assignedVeh.maxPayloadKg,
            maxAcKw = assignedVeh.maxAcKw,
            maxDcKw = assignedVeh.maxDcKw,
            ed25519PublicKeyB64 = pubKey,
            vehicleQrVerified = existingShift?.takeIf { it.vehicleId == assignedVeh.id }?.vehicleQrVerified
                ?: false,
            activeStationId = existingShift?.activeStationId,
            activeBayPort = existingShift?.activeBayPort,
            activeTargetSocPct = existingShift?.activeTargetSocPct,
            activeMaxKw = existingShift?.activeMaxKw,
            lastLat = assignedVeh.lastLat ?: 12.9352,
            lastLng = assignedVeh.lastLng ?: 77.6245,
            shiftSyncedAtMillis = nowMs,
            shiftExpiresAtMillis = nowMs + 24L * 3600_000L,
        )
        db.shiftDao().upsertShift(shift)

        val cachedDeliveries = deliveries.mapIndexed { idx, d ->
            val poly = matrixByPair["${d.orderCode}_PICKUP__${d.orderCode}_DROP"]?.polylineJson
                ?: listOf(listOf(d.pickupLat, d.pickupLng), listOf(d.dropLat, d.dropLng))
            CachedDeliveryEntity(
                id = d.id,
                orderCode = d.orderCode,
                pickupAddress = d.pickupAddress,
                pickupLat = d.pickupLat,
                pickupLng = d.pickupLng,
                dropAddress = d.dropAddress,
                dropLat = d.dropLat,
                dropLng = d.dropLng,
                distanceKm = d.distanceKm,
                estDurationMin = d.estDurationMin,
                elevationGainM = d.elevationGainM,
                payloadKg = d.payloadKg,
                windowStartIso = d.windowStart,
                windowEndIso = d.windowEnd,
                priority = d.priority,
                localStage = d.status,
                polylineJson = gson.toJson(poly),
                assignedVehicleId = d.assignedVehicleId,
                hasConflict = false,
                conflictMessage = null,
                sortOrder = idx,
            )
        }
        db.deliveryDao().replaceAll(cachedDeliveries)

        val cachedStations = stations.map { s ->
            val code = if (s.chargerType == "AC" && s.id == 1) "CS-DEPOT" else String.format("CS-%02d", s.id)
            val bands = (s.tariffScheduleJson["bands"] as? List<*>)
                ?.mapNotNull { it as? Map<*, *> }
                ?.joinToString(" | ") { "${it["label"]}: ₹${it["rate_inr_per_kwh"]}/kWh" }
                ?: "Standard ToU"
            CachedStationEntity(
                id = s.id,
                stationCode = code,
                name = s.name,
                address = s.address,
                lat = s.lat,
                lng = s.lng,
                totalPorts = s.totalPorts,
                availablePorts = s.availablePorts,
                chargerType = s.chargerType,
                maxPowerKw = s.maxPowerKw,
                siteGridCapKw = s.siteGridCapKw,
                tariffSummary = bands,
                status = s.status,
            )
        }
        db.stationDao().replaceAll(cachedStations)
        shift
    }

    /**
     * Verify a scanned QR payload purely offline against the cached Ed25519 public key.
     * On success, immediately mutates local Room shift state and queues an outbox event.
     */
    suspend fun verifyAndRecordQrOffline(rawQrText: String): QrVerifyResult = withContext(Dispatchers.IO) {
        val shift = db.shiftDao().getShift()
            ?: return@withContext QrVerifyResult.Rejected("No cached shift found. Sign in and sync online first.")

        val result = Ed25519QrVerifier.verify(rawQrText, shift.ed25519PublicKeyB64)
        if (result !is QrVerifyResult.Valid) {
            return@withContext result
        }

        val qrMapType: Map<String, Any?> = gson.fromJson(
            result.rawJson,
            object : TypeToken<Map<String, Any?>>() {}.type,
        )

        if (result.qrType == "VEH") {
            val scannedReg = (result.fields["reg"] as? String) ?: ""
            if (!scannedReg.equals(shift.regNumber, ignoreCase = true)) {
                return@withContext QrVerifyResult.Rejected(
                    "Vehicle QR mismatch: scanned $scannedReg, assigned shift EV is ${shift.regNumber}."
                )
            }
            db.shiftDao().setVehicleQrVerified(true)
            enqueueEvent(
                eventType = "QR_HANDOVER",
                vehicleId = shift.vehicleId,
                driverId = shift.driverId,
                deliveryId = null,
                payload = mapOf(
                    "qr_payload" to qrMapType,
                    "current_soc_pct" to shift.estimatedSocPct,
                ),
                qrSignature = result.signatureB64,
            )
        } else {
            val stnId = (result.fields["station_id"] as? String) ?: "CS-DEPOT"
            val port = (result.fields["port"] as? Number)?.toInt() ?: 1
            val maxKw = (result.fields["max_kw"] as? Number)?.toDouble() ?: shift.maxAcKw
            val isCheckingOut = shift.activeStationId == stnId && shift.activeBayPort == port
            val actionType = if (isCheckingOut) "BAY_CHECKOUT" else "BAY_CHECKIN"

            if (isCheckingOut) {
                db.shiftDao().updateChargingSession(null, null, null, null)
            } else {
                db.shiftDao().updateChargingSession(stnId, port, 80.0, maxKw)
            }

            enqueueEvent(
                eventType = actionType,
                vehicleId = shift.vehicleId,
                driverId = shift.driverId,
                deliveryId = null,
                payload = mapOf(
                    "qr_payload" to qrMapType,
                    "current_soc_pct" to shift.estimatedSocPct,
                ),
                qrSignature = result.signatureB64,
            )
        }

        result
    }

    suspend fun updateManualSoc(newSocPct: Double) = withContext(Dispatchers.IO) {
        val clamped = newSocPct.coerceIn(0.0, 100.0)
        val shift = db.shiftDao().getShift() ?: return@withContext
        db.shiftDao().updateCurrentAndEstimatedSoc(clamped)
        enqueueEvent(
            eventType = "SOC_UPDATE",
            vehicleId = shift.vehicleId,
            driverId = shift.driverId,
            deliveryId = null,
            payload = mapOf("current_soc_pct" to clamped),
            qrSignature = null,
        )
    }

    /**
     * Update real-time GPS coordinates in local Room cache immediately (works 100% offline),
     * and push live DEVICE ping to /backend if authenticated & online.
     */
    suspend fun updateLiveCoordinates(lat: Double, lng: Double) = withContext(Dispatchers.IO) {
        db.shiftDao().updateLastCoordinates(lat, lng)
        val shift = db.shiftDao().getShift() ?: return@withContext
        if (prefs.getToken().isNullOrBlank()) return@withContext
        runCatching {
            RetrofitClient.create(prefs).sendTelemetryPing(
                TelemetryPingRequestDto(
                    vehicleId = shift.vehicleId,
                    lat = lat,
                    lng = lng,
                    currentSocPct = null,
                    dataSource = "DEVICE",
                    idempotencyKey = UUID.randomUUID().toString(),
                )
            )
        }
    }

    suspend fun advanceDeliveryStage(
        delivery: CachedDeliveryEntity,
        nextLocalStage: String,
        recipientNote: String = "",
        proofPhotoPath: String? = null,
    ) = withContext(Dispatchers.IO) {
        val shift = db.shiftDao().getShift() ?: return@withContext
        db.deliveryDao().updateLocalStage(delivery.id, nextLocalStage)

        if (proofPhotoPath != null || recipientNote.isNotBlank()) {
            db.proofPhotoDao().insert(
                LocalProofPhotoEntity(
                    deliveryId = delivery.id,
                    filePath = proofPhotoPath ?: "",
                    recipientNote = recipientNote,
                    capturedAtMillis = System.currentTimeMillis(),
                )
            )
        }

        if (nextLocalStage == "COMPLETED") {
            val kwhUsed = BatteryRangeGuard.computeTripEnergyKwh(
                distanceKm = delivery.distanceKm,
                baseWhPerKm = shift.baseWhPerKm,
                sohPct = shift.sohPct,
                payloadKg = delivery.payloadKg,
                maxPayloadKg = shift.maxPayloadKg,
                elevationGainM = delivery.elevationGainM,
            )
            val socDrop = (kwhUsed / shift.batteryCapacityKwh.coerceAtLeast(0.1)) * 100.0
            val nextEst = (shift.estimatedSocPct - socDrop).coerceIn(0.0, 100.0)
            db.shiftDao().updateEstimatedSoc((nextEst * 10.0).toInt() / 10.0)
        }

        val backendStatus = when (nextLocalStage) {
            "ACCEPTED" -> "ACCEPTED"
            "IN_PROGRESS", "ARRIVED" -> "IN_PROGRESS"
            "COMPLETED" -> "COMPLETED"
            "DELAYED" -> "DELAYED"
            else -> "IN_PROGRESS"
        }

        val payload = mutableMapOf<String, Any?>(
            "delivery_id" to delivery.id,
            "status" to backendStatus,
            "milestone" to nextLocalStage,
        )
        if (recipientNote.isNotBlank()) payload["recipient_note"] = recipientNote
        if (!proofPhotoPath.isNullOrBlank()) payload["proof_photo_local"] = proofPhotoPath

        enqueueEvent(
            eventType = "DELIVERY_STATUS",
            vehicleId = shift.vehicleId,
            driverId = shift.driverId,
            deliveryId = delivery.id,
            payload = payload,
            qrSignature = null,
        )
    }

    private suspend fun enqueueEvent(
        eventType: String,
        vehicleId: Int?,
        driverId: Int?,
        deliveryId: Int?,
        payload: Map<String, Any?>,
        qrSignature: String?,
    ) {
        val nowMs = System.currentTimeMillis()
        val nowIso = DateTimeFormatter.ISO_INSTANT.format(
            Instant.ofEpochMilli(nowMs).atOffset(ZoneOffset.UTC)
        )
        val item = OutboxEventEntity(
            idempotencyKey = UUID.randomUUID().toString(),
            eventType = eventType,
            vehicleId = vehicleId,
            driverId = driverId,
            deliveryId = deliveryId,
            payloadJson = gson.toJson(payload),
            qrSignature = qrSignature,
            deviceTimestampIso = nowIso,
            deviceTimestampMillis = nowMs,
            retryCount = 0,
            syncStatus = OutboxEventEntity.STATUS_PENDING,
        )
        db.outboxDao().insert(item)
        scheduleBackgroundSync()
    }

    fun scheduleBackgroundSync() {
        val constraints = Constraints.Builder()
            .setRequiredNetworkType(NetworkType.CONNECTED)
            .build()
        val request = OneTimeWorkRequestBuilder<OutboxSyncWorker>()
            .setConstraints(constraints)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 15, TimeUnit.SECONDS)
            .build()

        WorkManager.getInstance(context).enqueueUniqueWork(
            OUTBOX_SYNC_WORK_NAME,
            ExistingWorkPolicy.APPEND_OR_REPLACE,
            request,
        )
    }

    suspend fun flushOutboxNow(): SyncOutcome = withContext(Dispatchers.IO) {
        val pending = db.outboxDao().getPendingChronological()
        if (pending.isEmpty()) {
            return@withContext SyncOutcome(syncedCount = 0, conflictCount = 0)
        }
        if (prefs.getToken().isNullOrBlank()) {
            return@withContext SyncOutcome(0, 0, "Not signed in.")
        }

        val keys = pending.map { it.idempotencyKey }
        db.outboxDao().updateStatuses(keys, OutboxEventEntity.STATUS_SYNCING)

        return@withContext try {
            val mapType = object : TypeToken<Map<String, Any?>>() {}.type
            val dtoEvents = pending.map { ev ->
                val parsedPayload: Map<String, Any?> = gson.fromJson(ev.payloadJson, mapType) ?: emptyMap()
                SyncEventItemDto(
                    idempotencyKey = ev.idempotencyKey,
                    eventType = ev.eventType,
                    vehicleId = ev.vehicleId,
                    driverId = ev.driverId,
                    deliveryId = ev.deliveryId,
                    payloadJson = parsedPayload,
                    deviceTimestamp = ev.deviceTimestampIso,
                )
            }

            val response = RetrofitClient.create(prefs)
                .syncOfflineEvents(OfflineSyncBatchRequestDto(events = dtoEvents))

            var synced = 0
            var conflicts = 0
            val eventByKey = pending.associateBy { it.idempotencyKey }

            for (res in response.results) {
                when (res.syncStatus) {
                    "APPLIED", "DUPLICATE_IGNORED" -> {
                        db.outboxDao().markSynced(res.idempotencyKey)
                        synced++
                    }
                    "CONFLICT" -> {
                        db.outboxDao().markConflict(res.idempotencyKey, res.detail)
                        eventByKey[res.idempotencyKey]?.deliveryId?.let { delId ->
                            db.deliveryDao().markConflict(delId, res.detail)
                        }
                        conflicts++
                    }
                }
            }
            SyncOutcome(syncedCount = synced, conflictCount = conflicts)
        } catch (ex: Exception) {
            db.outboxDao().incrementRetryAndResetPending(keys)
            SyncOutcome(
                syncedCount = 0,
                conflictCount = 0,
                errorMessage = ex.message ?: "Offline or unreachable backend",
            )
        }
    }

    fun logout() {
        prefs.clearSession()
    }

    companion object {
        const val OUTBOX_SYNC_WORK_NAME = "evfleetos_outbox_sync"
    }
}

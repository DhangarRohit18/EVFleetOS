package com.evfleetos.driver.ui

import android.Manifest
import android.app.AlertDialog
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Bundle
import android.text.InputType
import android.view.LayoutInflater
import android.view.View
import android.widget.EditText
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import androidx.recyclerview.widget.LinearLayoutManager
import com.evfleetos.driver.EvFleetApp
import com.evfleetos.driver.R
import com.evfleetos.driver.data.local.entity.CachedDeliveryEntity
import com.evfleetos.driver.data.local.entity.CachedShiftEntity
import com.evfleetos.driver.data.local.entity.CachedStationEntity
import com.evfleetos.driver.data.repository.DriverRepository
import com.evfleetos.driver.databinding.ActivityMainBinding
import com.evfleetos.driver.databinding.DialogCompleteDeliveryBinding
import com.evfleetos.driver.domain.BatteryRangeGuard
import com.evfleetos.driver.domain.RangeGuardAssessment
import com.evfleetos.driver.util.DeviceLocationTracker
import com.evfleetos.driver.util.NetworkMonitor
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.launch
import java.io.File
import java.io.FileOutputStream
import java.util.Locale

class MainActivity : AppCompatActivity() {
    private lateinit var binding: ActivityMainBinding
    private lateinit var repo: DriverRepository
    private lateinit var networkMonitor: NetworkMonitor
    private lateinit var locationTracker: DeviceLocationTracker
    private lateinit var adapter: DeliveryAdapter

    private val locationPermLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { grants ->
        val granted = grants.values.any { it }
        if (granted) {
            locationTracker.start()
        }
    }

    private var latestShift: CachedShiftEntity? = null
    private var latestDeliveries: List<CachedDeliveryEntity> = emptyList()
    private var latestStations: List<CachedStationEntity> = emptyList()
    private var latestRange: RangeGuardAssessment? = null
    private var isSyncingNow: Boolean = false

    private var pendingPhotoFile: File? = null
    private var pendingDialogBinding: DialogCompleteDeliveryBinding? = null
    private var compressedProofPath: String? = null

    private val takePictureLauncher = registerForActivityResult(
        ActivityResultContracts.TakePicture()
    ) { success ->
        val rawFile = pendingPhotoFile
        if (success && rawFile != null && rawFile.exists()) {
            val compressed = compressJpegProof(rawFile)
            compressedProofPath = compressed.absolutePath
            pendingDialogBinding?.tvProofStatus?.text =
                "Compressed JPEG saved (${compressed.length() / 1024} KB)"
        } else {
            pendingDialogBinding?.tvProofStatus?.text = "Photo capture cancelled"
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityMainBinding.inflate(layoutInflater)
        setContentView(binding.root)

        repo = (application as EvFleetApp).repository
        networkMonitor = NetworkMonitor(this)
        locationTracker = DeviceLocationTracker(this) { lat, lng ->
            lifecycleScope.launch {
                repo.updateLiveCoordinates(lat, lng)
            }
        }
        if (locationTracker.hasLocationPermission()) {
            locationTracker.start()
        } else {
            locationPermLauncher.launch(
                arrayOf(
                    Manifest.permission.ACCESS_FINE_LOCATION,
                    Manifest.permission.ACCESS_COARSE_LOCATION,
                )
            )
        }

        adapter = DeliveryAdapter(
            onPrimaryAction = { delivery, nextStage ->
                if (nextStage == "COMPLETED") {
                    showCompleteDeliveryDialog(delivery)
                } else {
                    lifecycleScope.launch {
                        repo.advanceDeliveryStage(delivery, nextStage)
                    }
                }
            },
            onReportDelay = { delivery ->
                showReportDelayDialog(delivery)
            },
        )

        binding.rvDeliveries.layoutManager = LinearLayoutManager(this)
        binding.rvDeliveries.adapter = adapter

        binding.btnQuickBattFromMap.setOnClickListener {
            startActivity(
                Intent(this, BatteryTelemetryActivity::class.java).apply {
                    addFlags(Intent.FLAG_ACTIVITY_REORDER_TO_FRONT or Intent.FLAG_ACTIVITY_NO_ANIMATION)
                }
            )
        }
        binding.btnScanQr.setOnClickListener {
            startActivity(Intent(this, QrScannerActivity::class.java))
        }
        binding.btnOpenOutbox.setOnClickListener {
            startActivity(Intent(this, OutboxActivity::class.java))
        }
        binding.btnEditSoc.setOnClickListener {
            showManualSocDialog()
        }
        binding.btnSyncNow.setOnClickListener {
            triggerManualSync()
        }
        binding.btnSyncShift.setOnClickListener {
            triggerShiftRefresh()
        }
        binding.btnEmergencySms.setOnClickListener {
            launchEmergencySmsIntent()
        }
        binding.tvSignOut.setOnClickListener {
            repo.logout()
            startActivity(Intent(this, LoginActivity::class.java))
            finish()
        }

        observeState()
        BottomNavHelper.setup(this, binding.bottomNav, R.id.nav_home)
    }

    override fun onResume() {
        super.onResume()
        BottomNavHelper.setup(this, binding.bottomNav, R.id.nav_home)
        if (locationTracker.hasLocationPermission()) {
            locationTracker.start()
        }
    }

    override fun onDestroy() {
        locationTracker.stop()
        super.onDestroy()
    }

    private fun observeState() {
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                launch {
                    combine(
                        networkMonitor.isOnline,
                        repo.pendingCountFlow,
                        repo.conflictCountFlow,
                    ) { online, pending, conflicts ->
                        Triple(online, pending, conflicts)
                    }.collect { (online, pending, conflicts) ->
                        binding.btnOpenOutbox.text = "Outbox ($pending)"
                        updateConnectivityBanner(online, pending, conflicts)
                    }
                }

                launch {
                    combine(
                        repo.shiftFlow,
                        repo.deliveriesFlow,
                        repo.stationsFlow,
                    ) { shift, deliveries, stations ->
                        Triple(shift, deliveries, stations)
                    }.collect { (shift, deliveries, stations) ->
                        latestShift = shift
                        latestDeliveries = deliveries
                        latestStations = stations
                        renderShiftAndDeliveries(shift, deliveries, stations)
                    }
                }
            }
        }
    }

    private fun updateConnectivityBanner(online: Boolean, pending: Int, conflicts: Int) {
        when {
            isSyncingNow -> {
                binding.bannerConnectivity.setBackgroundColor(getColor(R.color.blue_bg))
                binding.tvConnectivityStatus.text = "SYNCING... ($pending queued)"
            }
            !online -> {
                binding.bannerConnectivity.setBackgroundColor(getColor(R.color.amber_bg))
                binding.tvConnectivityStatus.text = "OFFLINE · $pending events queued"
            }
            pending > 0 -> {
                binding.bannerConnectivity.setBackgroundColor(getColor(R.color.blue_bg))
                binding.tvConnectivityStatus.text = "ONLINE · $pending events pending sync"
            }
            conflicts > 0 -> {
                binding.bannerConnectivity.setBackgroundColor(getColor(R.color.rose_bg))
                binding.tvConnectivityStatus.text = "ONLINE · $conflicts sync conflict(s) flagged"
            }
            else -> {
                binding.bannerConnectivity.setBackgroundColor(getColor(R.color.emerald_bg))
                binding.tvConnectivityStatus.text = "ONLINE · Synced"
            }
        }
    }

    private fun renderShiftAndDeliveries(
        shift: CachedShiftEntity?,
        deliveries: List<CachedDeliveryEntity>,
        stations: List<CachedStationEntity>,
    ) {
        binding.evRouteMapView.setMapState(shift, deliveries, stations)
        if (shift == null) {
            binding.tvDriverAndVehicle.text = "No Cached Shift"
            binding.tvHandoverBadge.text = "Sign in online to download shift"
            binding.tvGpsNearbyHeader.text = "Waiting for shift GPS cache"
            binding.tvGpsCoordinates.text = "Lat -- · Lng --"
            adapter.submitList(emptyList())
            return
        }

        val initials = shift.driverName
            .split(" ")
            .filter { it.isNotBlank() }
            .take(2)
            .joinToString("") { it.first().uppercaseChar().toString() }
            .ifBlank { "EV" }
        binding.tvDriverInitials.text = initials

        val nearestHub = stations.minByOrNull {
            BatteryRangeGuard.haversineKm(shift.lastLat, shift.lastLng, it.lat, it.lng) * 1.32
        }
        if (nearestHub != null) {
            val dKm = BatteryRangeGuard.haversineKm(shift.lastLat, shift.lastLng, nearestHub.lat, nearestHub.lng) * 1.32
            binding.tvGpsNearbyHeader.text = String.format(
                Locale.US,
                "Near %s (%.1f km)",
                nearestHub.name,
                dKm,
            )
        } else {
            binding.tvGpsNearbyHeader.text = "Live Route & Cached Bay Map"
        }
        binding.tvGpsCoordinates.text = String.format(
            Locale.US,
            "GPS %.4f, %.4f · %s",
            shift.lastLat,
            shift.lastLng,
            if (locationTracker.hasLocationPermission()) "DEVICE_GPS" else "CACHED_POS",
        )

        binding.tvDriverAndVehicle.text = "${shift.regNumber} · ${shift.vehicleModel}"
        binding.tvSocValue.text = "${shift.estimatedSocPct.toInt()}%"
        val socColor = when {
            shift.estimatedSocPct < 20.0 -> R.color.rose_solid
            shift.estimatedSocPct <= 50.0 -> R.color.amber_solid
            else -> R.color.emerald_solid
        }
        binding.tvSocValue.setTextColor(ContextCompat.getColor(this, socColor))

        if (shift.vehicleQrVerified) {
            binding.tvHandoverBadge.text = "QR Verified ✓ · Handover Checklist Unlocked"
            binding.tvHandoverBadge.setTextColor(getColor(R.color.emerald_solid))
        } else {
            binding.tvHandoverBadge.text = "Scan Vehicle QR to Unlock Checklist"
            binding.tvHandoverBadge.setTextColor(getColor(R.color.amber_solid))
        }

        binding.tvVehicleMeta.text =
            "Driver: ${shift.driverName} · Reserve ${shift.minReserveSocPct.toInt()}% · SoH ${shift.sohPct}%"

        if (!shift.activeStationId.isNullOrBlank()) {
            binding.tvChargingBanner.visibility = View.VISIBLE
            binding.tvChargingBanner.text =
                "CHARGING ACTIVE: ${shift.activeStationId} Port #${shift.activeBayPort ?: 1} · " +
                    "Target ${shift.activeTargetSocPct?.toInt() ?: 80}% · Max ${shift.activeMaxKw ?: shift.maxAcKw} kW"
        } else {
            binding.tvChargingBanner.visibility = View.GONE
        }

        val guard = BatteryRangeGuard.assess(shift, deliveries, stations)
        latestRange = guard

        if (guard.belowReserveRisk) {
            binding.cardRangeGuard.visibility = View.VISIBLE
            val stnText = if (guard.nearestStationName != null) {
                "Nearest charger: ${guard.nearestStationName} (~${guard.nearestStationDistanceKm} km, " +
                    "${guard.nearestStationType} ${guard.nearestStationMaxKw} kW)"
            } else {
                "No cached stations available"
            }
            binding.tvRangeGuardBody.text =
                "Pending deliveries require ~${guard.pendingKwh} kWh; projected SoC drops to " +
                    "${guard.projectedEndSocPct}% (below ${guard.minReserveSocPct.toInt()}% reserve). $stnText"
        } else {
            binding.cardRangeGuard.visibility = View.GONE
        }

        binding.btnEmergencySms.visibility = if (guard.showEmergencySms) View.VISIBLE else View.GONE
        binding.tvDeliveriesHeader.text = "Assigned Deliveries (${deliveries.size})"
        adapter.submitList(deliveries)
    }

    private fun triggerManualSync() {
        isSyncingNow = true
        updateConnectivityBanner(networkMonitor.checkCurrentConnectivity(), 0, 0)
        lifecycleScope.launch {
            val outcome = repo.flushOutboxNow()
            isSyncingNow = false
            val msg = when {
                outcome.errorMessage != null -> "Sync queued (offline): ${outcome.errorMessage}"
                outcome.conflictCount > 0 ->
                    "Synced ${outcome.syncedCount}, ${outcome.conflictCount} conflict(s) flagged!"
                outcome.syncedCount > 0 -> "Synced ${outcome.syncedCount} queued event(s)."
                else -> "All local actions already synced."
            }
            Toast.makeText(this@MainActivity, msg, Toast.LENGTH_SHORT).show()
        }
    }

    private fun triggerShiftRefresh() {
        lifecycleScope.launch {
            try {
                repo.syncShiftFromServer()
                Toast.makeText(this@MainActivity, "Shift cache refreshed.", Toast.LENGTH_SHORT).show()
            } catch (ex: Exception) {
                Toast.makeText(
                    this@MainActivity,
                    "Offline — continuing with local cached shift.",
                    Toast.LENGTH_SHORT,
                ).show()
            }
        }
    }

    private fun showManualSocDialog() {
        val input = EditText(this).apply {
            inputType = InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL
            hint = "Enter SoC % (0 - 100)"
            setText(latestShift?.estimatedSocPct?.toInt()?.toString() ?: "50")
        }
        AlertDialog.Builder(this)
            .setTitle("Manual Battery SoC Override")
            .setMessage("Updates local Safe-Range Guard immediately and queues SOC_UPDATE offline.")
            .setView(input)
            .setPositiveButton("Save") { _, _ ->
                val valSoc = input.text.toString().toDoubleOrNull()
                if (valSoc != null && valSoc in 0.0..100.0) {
                    lifecycleScope.launch { repo.updateManualSoc(valSoc) }
                } else {
                    Toast.makeText(this, "Enter valid SoC between 0 and 100.", Toast.LENGTH_SHORT).show()
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun showReportDelayDialog(delivery: CachedDeliveryEntity) {
        val input = EditText(this).apply {
            hint = "Reason (e.g., Traffic / Low battery)"
        }
        AlertDialog.Builder(this)
            .setTitle("Report Delay: ${delivery.orderCode}")
            .setView(input)
            .setPositiveButton("Submit Delay") { _, _ ->
                val note = input.text.toString().trim().ifBlank { "Driver reported delay" }
                lifecycleScope.launch {
                    repo.advanceDeliveryStage(delivery, "DELAYED", recipientNote = note)
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun showCompleteDeliveryDialog(delivery: CachedDeliveryEntity) {
        compressedProofPath = null
        val dialogBinding = DialogCompleteDeliveryBinding.inflate(LayoutInflater.from(this))
        pendingDialogBinding = dialogBinding

        dialogBinding.btnCaptureProofPhoto.setOnClickListener {
            val proofsDir = File(filesDir, "proofs").apply { mkdirs() }
            val rawPhoto = File(proofsDir, "raw_${delivery.id}_${System.currentTimeMillis()}.jpg")
            pendingPhotoFile = rawPhoto
            val uri: Uri = FileProvider.getUriForFile(
                this,
                "${packageName}.fileprovider",
                rawPhoto,
            )
            takePictureLauncher.launch(uri)
        }

        AlertDialog.Builder(this)
            .setTitle("Complete ${delivery.orderCode}")
            .setView(dialogBinding.root)
            .setPositiveButton("Complete Delivery") { _, _ ->
                val note = dialogBinding.etRecipientNote.text.toString().trim()
                lifecycleScope.launch {
                    repo.advanceDeliveryStage(
                        delivery = delivery,
                        nextLocalStage = "COMPLETED",
                        recipientNote = note,
                        proofPhotoPath = compressedProofPath,
                    )
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    private fun compressJpegProof(rawFile: File): File {
        val opts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(rawFile.absolutePath, opts)
        var sample = 1
        while (opts.outWidth / sample > 1024 || opts.outHeight / sample > 1024) {
            sample *= 2
        }
        val decodeOpts = BitmapFactory.Options().apply { inSampleSize = sample }
        val bmp = BitmapFactory.decodeFile(rawFile.absolutePath, decodeOpts) ?: return rawFile
        val outFile = File(rawFile.parentFile, "proof_${System.currentTimeMillis()}.jpg")
        FileOutputStream(outFile).use { fos ->
            bmp.compress(Bitmap.CompressFormat.JPEG, 65, fos)
        }
        bmp.recycle()
        rawFile.delete()
        return outFile
    }

    private fun launchEmergencySmsIntent() {
        val shift = latestShift ?: return
        val anyDelayed = latestDeliveries.any { it.localStage == "DELAYED" }
        val body = BatteryRangeGuard.buildEmergencySmsBody(
            vehicleQrId = shift.vehicleQrId,
            socPct = shift.estimatedSocPct,
            deliveryCode = latestRange?.primaryAlertOrderCode,
            isDelayed = anyDelayed,
        )
        val smsIntent = Intent(Intent.ACTION_SENDTO).apply {
            data = Uri.parse("smsto:")
            putExtra("sms_body", body)
        }
        if (smsIntent.resolveActivity(packageManager) != null) {
            startActivity(smsIntent)
        } else {
            Toast.makeText(this, "SMS payload: $body", Toast.LENGTH_LONG).show()
        }
    }
}

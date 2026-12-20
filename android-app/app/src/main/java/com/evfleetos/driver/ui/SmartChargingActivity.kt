package com.evfleetos.driver.ui

import android.app.AlertDialog
import android.content.Intent
import android.content.res.ColorStateList
import android.net.Uri
import android.os.Bundle
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import com.evfleetos.driver.EvFleetApp
import com.evfleetos.driver.R
import com.evfleetos.driver.data.local.entity.CachedDeliveryEntity
import com.evfleetos.driver.data.local.entity.CachedShiftEntity
import com.evfleetos.driver.data.local.entity.CachedStationEntity
import com.evfleetos.driver.data.repository.DriverRepository
import com.evfleetos.driver.databinding.ActivitySmartChargingBinding
import com.evfleetos.driver.domain.BatteryRangeGuard
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.launch
import java.util.Locale

class SmartChargingActivity : AppCompatActivity() {
    private lateinit var binding: ActivitySmartChargingBinding
    private lateinit var repo: DriverRepository

    private var recommendedStation: CachedStationEntity? = null
    private var latestDeliveries: List<CachedDeliveryEntity> = emptyList()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivitySmartChargingBinding.inflate(layoutInflater)
        setContentView(binding.root)

        repo = (application as EvFleetApp).repository

        binding.btnScanBayQrFromCharging.setOnClickListener {
            startActivity(Intent(this, QrScannerActivity::class.java))
        }

        binding.btnNavigateToStation.setOnClickListener {
            val stn = recommendedStation
            if (stn == null) {
                Toast.makeText(this, "No cached charging station found.", Toast.LENGTH_SHORT).show()
                return@setOnClickListener
            }
            val uri = Uri.parse(
                "geo:${stn.lat},${stn.lng}?q=${stn.lat},${stn.lng}(${Uri.encode(stn.name)})"
            )
            val intent = Intent(Intent.ACTION_VIEW, uri)
            if (intent.resolveActivity(packageManager) != null) {
                startActivity(intent)
            } else {
                Toast.makeText(
                    this,
                    "Maps app unavailable. Coordinates: ${stn.lat}, ${stn.lng}",
                    Toast.LENGTH_LONG,
                ).show()
            }
        }

        binding.btnReportChargerBusy.setOnClickListener {
            confirmChargerBusyDelay()
        }

        observeStations()
    }

    override fun onResume() {
        super.onResume()
        BottomNavHelper.setup(this, binding.bottomNav, R.id.nav_charging)
    }

    private fun observeStations() {
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                combine(
                    repo.shiftFlow,
                    repo.deliveriesFlow,
                    repo.stationsFlow,
                ) { shift, deliveries, stations ->
                    Triple(shift, deliveries, stations)
                }.collect { (shift, deliveries, stations) ->
                    latestDeliveries = deliveries
                    renderChargingAdvisor(shift, stations)
                }
            }
        }
    }

    private fun renderChargingAdvisor(
        shift: CachedShiftEntity?,
        stations: List<CachedStationEntity>,
    ) {
        if (stations.isEmpty()) {
            recommendedStation = null
            binding.tvChargeBadge.text = "NO CACHED STATIONS"
            binding.tvChargeStationName.text = "Sync shift online to cache charging directory"
            binding.tvChargeStationAddr.text = ""
            binding.tvChargeStationSpecs.text = ""
            binding.tvChargeTariff.text = ""
            return
        }

        val activeCode = shift?.activeStationId
        val activeMatch = if (!activeCode.isNullOrBlank()) {
            stations.firstOrNull {
                it.stationCode.equals(activeCode, ignoreCase = true) ||
                    "CS-${it.id}".equals(activeCode, ignoreCase = true)
            }
        } else {
            null
        }

        val refLat = shift?.lastLat ?: stations.first().lat
        val refLng = shift?.lastLng ?: stations.first().lng
        val ranked = stations.sortedBy { stn ->
            BatteryRangeGuard.haversineKm(refLat, refLng, stn.lat, stn.lng) * 1.32
        }
        val target = activeMatch ?: ranked.first()
        recommendedStation = target

        val distKm = BatteryRangeGuard.haversineKm(refLat, refLng, target.lat, target.lng) * 1.32

        if (activeMatch != null && shift != null) {
            binding.tvChargeBadge.backgroundTintList =
                ColorStateList.valueOf(ContextCompat.getColor(this, R.color.emerald_bg))
            binding.tvChargeBadge.text =
                "ACTIVE CHARGING BAY #${shift.activeBayPort ?: 1} · TARGET ${shift.activeTargetSocPct?.toInt() ?: 80}%"
        } else {
            binding.tvChargeBadge.backgroundTintList =
                ColorStateList.valueOf(ContextCompat.getColor(this, R.color.blue_bg))
            binding.tvChargeBadge.text = String.format(
                Locale.US,
                "NEAREST CACHED HUB · ~%.1f km AWAY",
                distKm,
            )
        }

        binding.tvChargeStationName.text = target.name
        binding.tvChargeStationAddr.text = target.address
        binding.tvChargeStationSpecs.text = String.format(
            Locale.US,
            "%s · %.1f kW max · %d/%d ports free · Site cap %.0f kW",
            target.chargerType,
            target.maxPowerKw,
            target.availablePorts,
            target.totalPorts,
            target.siteGridCapKw,
        )

        val altSummary = ranked.drop(if (activeMatch == null) 1 else 0)
            .filter { it.id != target.id }
            .take(2)
            .joinToString("\n") { alt ->
                val d = BatteryRangeGuard.haversineKm(refLat, refLng, alt.lat, alt.lng) * 1.32
                String.format(
                    Locale.US,
                    "Alt: %s (%.1f km, %s %.0f kW, %d/%d ports)",
                    alt.name,
                    d,
                    alt.chargerType,
                    alt.maxPowerKw,
                    alt.availablePorts,
                    alt.totalPorts,
                )
            }

        val tariffLine = target.tariffSummary.ifBlank { "Standard ToU schedule cached" }
        binding.tvChargeTariff.text = if (altSummary.isNotBlank()) {
            "Tariff: $tariffLine\n\n$altSummary"
        } else {
            "Tariff: $tariffLine"
        }
    }

    private fun confirmChargerBusyDelay() {
        val activeDelivery = latestDeliveries.firstOrNull {
            it.localStage !in listOf("COMPLETED", "DELAYED")
        }
        if (activeDelivery == null) {
            Toast.makeText(
                this,
                "No pending delivery to flag. Charger status noted locally.",
                Toast.LENGTH_SHORT,
            ).show()
            return
        }
        val stnName = recommendedStation?.name ?: "charging bay"
        AlertDialog.Builder(this)
            .setTitle("Report Charger Bay Busy")
            .setMessage("Mark ${activeDelivery.orderCode} as DELAYED offline due to $stnName congestion?")
            .setPositiveButton("Queue Offline") { _, _ ->
                lifecycleScope.launch {
                    repo.advanceDeliveryStage(
                        delivery = activeDelivery,
                        nextLocalStage = "DELAYED",
                        recipientNote = "Charger bay busy at $stnName (queued offline)",
                    )
                    Toast.makeText(
                        this@SmartChargingActivity,
                        "Charger delay queued in Room outbox.",
                        Toast.LENGTH_SHORT,
                    ).show()
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }
}

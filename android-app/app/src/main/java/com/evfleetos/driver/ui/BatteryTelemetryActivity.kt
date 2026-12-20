package com.evfleetos.driver.ui

import android.app.AlertDialog
import android.content.Intent
import android.content.res.ColorStateList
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
import com.evfleetos.driver.databinding.ActivityBatteryTelemetryBinding
import com.evfleetos.driver.domain.BatteryRangeGuard
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.launch
import java.util.Locale

class BatteryTelemetryActivity : AppCompatActivity() {
    private lateinit var binding: ActivityBatteryTelemetryBinding
    private lateinit var repo: DriverRepository

    private var latestShift: CachedShiftEntity? = null
    private var latestDeliveries: List<CachedDeliveryEntity> = emptyList()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityBatteryTelemetryBinding.inflate(layoutInflater)
        setContentView(binding.root)

        repo = (application as EvFleetApp).repository

        binding.btnCycleWireframeNode.setOnClickListener {
            binding.evWireframeView.cycleNode()
        }

        binding.btnOpenSmartChargingFromBatt.setOnClickListener {
            startActivity(
                Intent(this, SmartChargingActivity::class.java).apply {
                    addFlags(Intent.FLAG_ACTIVITY_REORDER_TO_FRONT or Intent.FLAG_ACTIVITY_NO_ANIMATION)
                }
            )
        }

        binding.btnReportLowSocOffline.setOnClickListener {
            confirmAndQueueLowSocOffline()
        }

        observeTelemetry()
    }

    override fun onResume() {
        super.onResume()
        BottomNavHelper.setup(this, binding.bottomNav, R.id.nav_battery)
    }

    private fun observeTelemetry() {
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                combine(
                    repo.shiftFlow,
                    repo.deliveriesFlow,
                    repo.stationsFlow,
                ) { shift, deliveries, stations ->
                    Triple(shift, deliveries, stations)
                }.collect { (shift, deliveries, stations) ->
                    latestShift = shift
                    latestDeliveries = deliveries
                    renderTelemetry(shift, deliveries, stations)
                }
            }
        }
    }

    private fun renderTelemetry(
        shift: CachedShiftEntity?,
        deliveries: List<CachedDeliveryEntity>,
        stations: List<CachedStationEntity>,
    ) {
        if (shift == null) {
            binding.tvBattHeaderTitle.text = "No Cached EV Telemetry"
            binding.tvBattHeaderSub.text = "Sign in & sync shift while online first"
            binding.progressBattSoc.progress = 0
            binding.tvBattSocPct.text = "--%"
            binding.evWireframeView.setTelemetry(0, 0.0, 0.0)
            binding.tvBattRangeSummary.text = "Est. Remaining Range: -- km"
            binding.tvBattRouteForecast.text = "No cached deliveries in Room."
            binding.tvBattDelayVerdict.text = "STATUS: WAITING FOR SHIFT CACHE"
            return
        }

        val socInt = shift.estimatedSocPct.toInt().coerceIn(0, 100)
        val estRangeKm = BatteryRangeGuard.estimateRemainingRangeKm(shift)
        val assessment = BatteryRangeGuard.assess(shift, deliveries, stations)

        binding.tvBattHeaderTitle.text = "${shift.regNumber} · ${shift.vehicleModel}"
        binding.tvBattHeaderSub.text =
            "Offline Room Cache · Modeled (${String.format(Locale.US, "%.0f", shift.batteryCapacityKwh)} kWh pack)"

        val socColorRes = when {
            socInt < 20 -> R.color.rose_solid
            socInt < 45 -> R.color.amber_solid
            else -> R.color.emerald_solid
        }
        val socColor = ContextCompat.getColor(this, socColorRes)
        binding.progressBattSoc.setProgressCompat(socInt, true)
        binding.progressBattSoc.setIndicatorColor(socColor)
        binding.tvBattSocPct.text = "$socInt%"
        binding.tvBattSocPct.setTextColor(socColor)

        binding.evWireframeView.setTelemetry(
            socPercent = socInt,
            rangeKm = estRangeKm,
            healthPercent = shift.sohPct,
        )

        binding.tvBattRangeSummary.text = String.format(
            Locale.US,
            "Est. Remaining Range: %.1f km · Pack SoH %.1f%% · Reserve ≥ %.0f%%",
            estRangeKm,
            shift.sohPct,
            shift.minReserveSocPct,
        )

        val pendingCount = deliveries.count {
            it.localStage != "COMPLETED" && it.localStage != "DELAYED"
        }
        val nearestText = if (assessment.nearestStationName != null) {
            "Nearest hub: ${assessment.nearestStationName} (~${assessment.nearestStationDistanceKm} km, ${assessment.nearestStationType} ${assessment.nearestStationMaxKw?.toInt()} kW)"
        } else {
            "No cached charging stations available"
        }
        binding.tvBattRouteForecast.text = String.format(
            Locale.US,
            "%d remaining stop(s) need ~%.2f kWh · Projected arrival SoC: %.1f%%\n%s",
            pendingCount,
            assessment.pendingKwh,
            assessment.projectedEndSocPct,
            nearestText,
        )

        if (assessment.belowReserveRisk || shift.estimatedSocPct < shift.minReserveSocPct) {
            binding.tvBattDelayVerdict.backgroundTintList =
                ColorStateList.valueOf(ContextCompat.getColor(this, R.color.rose_bg))
            binding.tvBattDelayVerdict.text = String.format(
                Locale.US,
                "CHARGE-DELAY GUARD: RISK — Projected finish %.1f%% drops below %.0f%% reserve. Charge before dispatching.",
                assessment.projectedEndSocPct,
                shift.minReserveSocPct,
            )
        } else {
            binding.tvBattDelayVerdict.backgroundTintList =
                ColorStateList.valueOf(ContextCompat.getColor(this, R.color.emerald_bg))
            binding.tvBattDelayVerdict.text = String.format(
                Locale.US,
                "CHARGE-DELAY GUARD: APPROVED — Projected %.1f%% meets %.0f%% reserve floor.",
                assessment.projectedEndSocPct,
                shift.minReserveSocPct,
            )
        }
    }

    private fun confirmAndQueueLowSocOffline() {
        val shift = latestShift
        if (shift == null) {
            Toast.makeText(this, "No shift loaded", Toast.LENGTH_SHORT).show()
            return
        }
        val activeDelivery = latestDeliveries.firstOrNull {
            it.localStage !in listOf("COMPLETED", "DELAYED")
        }
        val message = if (activeDelivery != null) {
            "Queue SOC_UPDATE (${shift.estimatedSocPct.toInt()}%) and mark active stop ${activeDelivery.orderCode} as DELAYED offline in Room?"
        } else {
            "Queue offline SOC_UPDATE (${shift.estimatedSocPct.toInt()}%) alert to dispatch outbox?"
        }

        AlertDialog.Builder(this)
            .setTitle("Queue Low-Battery Alert Offline")
            .setMessage(message)
            .setPositiveButton("Queue Offline") { _, _ ->
                lifecycleScope.launch {
                    repo.updateManualSoc(shift.estimatedSocPct)
                    if (activeDelivery != null) {
                        repo.advanceDeliveryStage(
                            delivery = activeDelivery,
                            nextLocalStage = "DELAYED",
                            recipientNote = "Low battery offline report (${shift.estimatedSocPct.toInt()}% SoC)",
                        )
                    }
                    Toast.makeText(
                        this@BatteryTelemetryActivity,
                        "Queued offline alert in Room outbox (will sync automatically online).",
                        Toast.LENGTH_LONG,
                    ).show()
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }
}

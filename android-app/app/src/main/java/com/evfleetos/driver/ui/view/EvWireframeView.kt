package com.evfleetos.driver.ui.view

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.RectF
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View
import androidx.core.content.ContextCompat
import com.evfleetos.driver.R
import java.util.Locale

/**
 * Interactive EV blueprint telemetry canvas merged from EVApp VoltOpsEvWireframeView
 * and styled for EV FleetOS high-contrast obsidian driver UI (100% offline-capable).
 */
class EvWireframeView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0,
) : View(context, attrs, defStyleAttr) {

    private val density = context.resources.displayMetrics.density
    private fun dp(v: Float): Float = v * density

    private val chassisStroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(context, R.color.text_muted)
        style = Paint.Style.STROKE
        strokeWidth = dp(1.5f)
    }
    private val innerWirePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(context, R.color.border_slate)
        style = Paint.Style.STROKE
        strokeWidth = dp(1.1f)
    }
    private val batteryWirePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(context, R.color.cyan_solid)
        style = Paint.Style.STROKE
        strokeWidth = dp(1.3f)
    }
    private val hotspotHaloPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val hotspotDotPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val calloutBgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(context, R.color.bg_panel)
        style = Paint.Style.FILL
    }
    private val calloutBorderPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(context, R.color.border_slate)
        style = Paint.Style.STROKE
        strokeWidth = dp(1.2f)
    }
    private val titlePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(context, R.color.text_primary)
        textSize = dp(13f)
        isFakeBoldText = true
    }
    private val subPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(context, R.color.text_secondary)
        textSize = dp(11.5f)
    }

    private var socPercent: Int = 88
    private var rangeKm: Double = 110.0
    private var healthPercent: Double = 97.5
    private var selectedNode: Int = 0

    fun setTelemetry(socPercent: Int, rangeKm: Double, healthPercent: Double) {
        this.socPercent = socPercent.coerceIn(0, 100)
        this.rangeKm = rangeKm.coerceAtLeast(0.0)
        this.healthPercent = healthPercent.coerceIn(0.0, 100.0)
        invalidate()
    }

    fun cycleNode() {
        selectedNode = (selectedNode + 1) % 3
        invalidate()
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (event.action == MotionEvent.ACTION_UP) {
            val yRatio = event.y / width.coerceAtLeast(1).toFloat().let { height.coerceAtLeast(1).toFloat() }
            selectedNode = when {
                yRatio < 0.35f -> 1
                yRatio < 0.68f -> 0
                else -> 2
            }
            invalidate()
            return true
        }
        return true
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val w = width.toFloat()
        val h = height.toFloat()
        canvas.drawColor(ContextCompat.getColor(context, R.color.bg_surface))

        val cx = w * 0.34f
        val carW = minOf(w * 0.38f, dp(146f))
        val carH = minOf(h * 0.82f, dp(236f))
        val left = cx - carW / 2f
        val top = (h - carH) / 2f
        val right = cx + carW / 2f
        val bottom = top + carH

        val wheelW = carW * 0.12f
        val wheelH = carH * 0.15f
        canvas.drawRoundRect(RectF(left - wheelW * 0.45f, top + carH * 0.14f, left + wheelW * 0.55f, top + carH * 0.14f + wheelH), dp(5f), dp(5f), innerWirePaint)
        canvas.drawRoundRect(RectF(right - wheelW * 0.55f, top + carH * 0.14f, right + wheelW * 0.45f, top + carH * 0.14f + wheelH), dp(5f), dp(5f), innerWirePaint)
        canvas.drawRoundRect(RectF(left - wheelW * 0.45f, bottom - carH * 0.28f, left + wheelW * 0.55f, bottom - carH * 0.28f + wheelH), dp(5f), dp(5f), innerWirePaint)
        canvas.drawRoundRect(RectF(right - wheelW * 0.55f, bottom - carH * 0.28f, right + wheelW * 0.45f, bottom - carH * 0.28f + wheelH), dp(5f), dp(5f), innerWirePaint)

        canvas.drawRoundRect(RectF(left, top, right, bottom), carW * 0.26f, carH * 0.12f, chassisStroke)
        canvas.drawRoundRect(RectF(left + dp(6f), top + dp(8f), right - dp(6f), bottom - dp(8f)), carW * 0.22f, carH * 0.10f, innerWirePaint)

        val batteryPack = RectF(left + carW * 0.21f, top + carH * 0.44f, right - carW * 0.21f, top + carH * 0.72f)
        canvas.drawRoundRect(batteryPack, dp(6f), dp(6f), batteryWirePaint)
        for (i in 1..3) {
            val cellY = batteryPack.top + (batteryPack.height() * i / 4f)
            canvas.drawLine(batteryPack.left + dp(4f), cellY, batteryPack.right - dp(4f), cellY, innerWirePaint)
        }

        val frontModule = RectF(left + carW * 0.26f, top + carH * 0.08f, right - carW * 0.26f, top + carH * 0.19f)
        canvas.drawRoundRect(frontModule, dp(5f), dp(5f), innerWirePaint)
        canvas.drawLine(cx, frontModule.bottom, cx, batteryPack.top, innerWirePaint)

        val rearAxle = RectF(left + carW * 0.25f, top + carH * 0.78f, right - carW * 0.25f, top + carH * 0.87f)
        canvas.drawRoundRect(rearAxle, dp(5f), dp(5f), innerWirePaint)
        canvas.drawLine(cx, batteryPack.bottom, cx, rearAxle.top, innerWirePaint)

        val dotY: Float
        val cardTitle: String
        val cardSub1: String
        val cardSub2: String
        val dotColor: Int

        when (selectedNode) {
            1 -> {
                dotY = top + carH * 0.14f
                cardTitle = "Thermal / Cabin"
                cardSub1 = "Aux load modeled"
                cardSub2 = "Cached offline spec"
                dotColor = ContextCompat.getColor(context, R.color.amber_solid)
            }
            2 -> {
                dotY = top + carH * 0.82f
                cardTitle = "e-Axle Inverter"
                cardSub1 = "Regen recovery ON"
                cardSub2 = "SoH: ${String.format(Locale.US, "%.1f%%", healthPercent)}"
                dotColor = ContextCompat.getColor(context, R.color.cyan_solid)
            }
            else -> {
                dotY = top + carH * 0.57f
                cardTitle = "HV Battery Pack"
                cardSub1 = String.format(Locale.US, "SoC: %d%% · %.0f km", socPercent, rangeKm)
                cardSub2 = String.format(Locale.US, "SoH: %.1f%%", healthPercent)
                dotColor = when {
                    socPercent < 20 -> ContextCompat.getColor(context, R.color.rose_solid)
                    socPercent <= 35 -> ContextCompat.getColor(context, R.color.amber_solid)
                    else -> ContextCompat.getColor(context, R.color.emerald_solid)
                }
            }
        }

        hotspotHaloPaint.color = dotColor
        hotspotHaloPaint.alpha = 70
        canvas.drawCircle(cx, dotY, dp(14f), hotspotHaloPaint)
        hotspotDotPaint.color = dotColor
        canvas.drawCircle(cx, dotY, dp(5.5f), hotspotDotPaint)

        val cardW = minOf(dp(170f), w * 0.48f)
        val cardH = dp(74f)
        val cardLeft = minOf(w - cardW - dp(8f), cx + carW * 0.58f)
        val cardTop = maxOf(dp(10f), minOf(h - cardH - dp(12f), dotY - cardH / 2f))
        val calloutRect = RectF(cardLeft, cardTop, cardLeft + cardW, cardTop + cardH)
        canvas.drawRoundRect(calloutRect, dp(12f), dp(12f), calloutBgPaint)
        canvas.drawRoundRect(calloutRect, dp(12f), dp(12f), calloutBorderPaint)

        canvas.drawText(cardTitle, cardLeft + dp(12f), cardTop + dp(22f), titlePaint)
        canvas.drawText(cardSub1, cardLeft + dp(12f), cardTop + dp(43f), subPaint)
        canvas.drawText(cardSub2, cardLeft + dp(12f), cardTop + dp(60f), subPaint)
    }
}

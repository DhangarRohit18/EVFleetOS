package com.evfleetos.driver.ui.view

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.util.AttributeSet
import android.view.View
import androidx.core.content.ContextCompat
import com.evfleetos.driver.R
import com.evfleetos.driver.data.local.entity.CachedDeliveryEntity
import com.evfleetos.driver.data.local.entity.CachedShiftEntity
import com.evfleetos.driver.data.local.entity.CachedStationEntity

/**
 * Interactive dark-mode route & nearby station map canvas extracted from EVApp VoltOpsRouteMapView
 * and unified with EV FleetOS offline Room shift, deliveries, stations, and real-time GPS state.
 */
class EvRouteMapView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0,
) : View(context, attrs, defStyleAttr) {

    private val density = context.resources.displayMetrics.density
    private fun dp(v: Float): Float = v * density

    private val mapBgColor = ContextCompat.getColor(context, R.color.map_land)
    private val roadMinorPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(context, R.color.map_grid)
        strokeWidth = dp(1f)
    }
    private val roadMajorPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(context, R.color.map_road)
        strokeWidth = dp(6f)
    }
    private val routeLinePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(context, R.color.voltops_black)
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
        strokeWidth = dp(3.5f)
    }
    private val stationAcPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(context, R.color.cyan_solid)
        style = Paint.Style.FILL
    }
    private val stationDcPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(context, R.color.amber_solid)
        style = Paint.Style.FILL
    }
    private val stopPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
    }
    private val ringPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(context, R.color.bg_surface)
        style = Paint.Style.FILL
    }
    private val gpsHaloPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(context, R.color.emerald_solid)
        alpha = 72
        style = Paint.Style.FILL
    }
    private val gpsDotPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(context, R.color.emerald_solid)
        style = Paint.Style.FILL
    }
    private val textTagPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(context, R.color.text_on_accent)
        textSize = dp(9.5f)
        isFakeBoldText = true
        textAlign = Paint.Align.CENTER
    }
    private val hintPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ContextCompat.getColor(context, R.color.text_muted)
        textSize = dp(12f)
    }

    private var shift: CachedShiftEntity? = null
    private var deliveries: List<CachedDeliveryEntity> = emptyList()
    private var stations: List<CachedStationEntity> = emptyList()

    fun setMapState(
        shift: CachedShiftEntity?,
        deliveries: List<CachedDeliveryEntity>,
        stations: List<CachedStationEntity>,
    ) {
        this.shift = shift
        this.deliveries = deliveries
        this.stations = stations
        invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val w = width.toFloat()
        val h = height.toFloat()
        canvas.drawColor(mapBgColor)

        val step = dp(34f)
        var gx = step
        while (gx < w) {
            canvas.drawLine(gx, 0f, gx, h, roadMinorPaint)
            gx += step
        }
        var gy = step
        while (gy < h) {
            canvas.drawLine(0f, gy, w, gy, roadMinorPaint)
            gy += step
        }
        canvas.drawLine(0f, h * 0.42f, w, h * 0.50f, roadMajorPaint)
        canvas.drawLine(w * 0.30f, 0f, w * 0.38f, h, roadMajorPaint)
        canvas.drawLine(w * 0.72f, 0f, w * 0.64f, h, roadMajorPaint)

        val points = mutableListOf<Pair<Double, Double>>()
        shift?.let { points.add(it.lastLat to it.lastLng) }
        deliveries.forEach {
            points.add(it.pickupLat to it.pickupLng)
            points.add(it.dropLat to it.dropLng)
        }
        stations.forEach { points.add(it.lat to it.lng) }

        if (points.isEmpty()) {
            canvas.drawText("Waiting for cached shift coordinates...", dp(20f), h * 0.55f, hintPaint)
            return
        }

        var minLat = Double.MAX_VALUE
        var maxLat = -Double.MAX_VALUE
        var minLng = Double.MAX_VALUE
        var maxLng = -Double.MAX_VALUE
        for ((lat, lng) in points) {
            if (lat < minLat) minLat = lat
            if (lat > maxLat) maxLat = lat
            if (lng < minLng) minLng = lng
            if (lng > maxLng) maxLng = lng
        }
        val latSpan = (maxLat - minLat).coerceAtLeast(0.015)
        val lngSpan = (maxLng - minLng).coerceAtLeast(0.015)

        val padX = dp(32f)
        val padTop = dp(52f)
        val padBot = dp(48f)
        val drawW = (w - padX * 2f).coerceAtLeast(dp(80f))
        val drawH = (h - padTop - padBot).coerceAtLeast(dp(60f))

        fun mapX(lng: Double): Float = (padX + ((lng - minLng) / lngSpan) * drawW).toFloat()
        fun mapY(lat: Double): Float = (h - padBot - ((lat - minLat) / latSpan) * drawH).toFloat()

        // 1. Delivery routes
        for (d in deliveries) {
            val px = mapX(d.pickupLng)
            val py = mapY(d.pickupLat)
            val dx = mapX(d.dropLng)
            val dy = mapY(d.dropLat)
            val p = Path().apply {
                moveTo(px, py)
                lineTo(dx, dy)
            }
            canvas.drawPath(p, routeLinePaint)
        }

        // 2. Nearby Charging Stations (squares)
        val sq = dp(8f)
        for (s in stations) {
            val sx = mapX(s.lng)
            val sy = mapY(s.lat)
            val p = if (s.chargerType == "DC") stationDcPaint else stationAcPaint
            canvas.drawRoundRect(
                RectF(sx - sq - dp(2f), sy - sq - dp(2f), sx + sq + dp(2f), sy + sq + dp(2f)),
                dp(4f),
                dp(4f),
                ringPaint,
            )
            canvas.drawRoundRect(
                RectF(sx - sq, sy - sq, sx + sq, sy + sq),
                dp(3f),
                dp(3f),
                p,
            )
            canvas.drawText(s.chargerType, sx, sy + dp(3.5f), textTagPaint)
        }

        // 3. Delivery Stops
        deliveries.forEachIndexed { idx, d ->
            val sx = mapX(d.dropLng)
            val sy = mapY(d.dropLat)
            stopPaint.color = ContextCompat.getColor(
                context,
                when (d.localStage) {
                    "COMPLETED" -> R.color.emerald_solid
                    "DELAYED" -> R.color.rose_solid
                    else -> R.color.amber_solid
                },
            )
            canvas.drawCircle(sx, sy, dp(10.5f), ringPaint)
            canvas.drawCircle(sx, sy, dp(8.5f), stopPaint)
            canvas.drawText("${idx + 1}", sx, sy + dp(3.2f), textTagPaint)
        }

        // 4. Real-Time Driver EV GPS Location Beacon
        shift?.let { s ->
            val dx = mapX(s.lastLng)
            val dy = mapY(s.lastLat)
            canvas.drawCircle(dx, dy, dp(19f), gpsHaloPaint)
            canvas.drawCircle(dx, dy, dp(9.5f), ringPaint)
            canvas.drawCircle(dx, dy, dp(7.5f), gpsDotPaint)
        }
    }
}

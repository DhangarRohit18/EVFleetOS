package com.evfleetos.driver.util

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Bundle
import android.os.Looper
import androidx.core.content.ContextCompat

/**
 * Lightweight offline-capable GPS tracker powered directly by Android LocationManager
 * (GPS + Network providers; zero Play Services dependency so it operates reliably in Airplane Mode).
 */
class DeviceLocationTracker(
    private val context: Context,
    private val onLocationChanged: (lat: Double, lng: Double) -> Unit,
) {
    private val locationManager =
        context.getSystemService(Context.LOCATION_SERVICE) as LocationManager

    private val listener = object : LocationListener {
        override fun onLocationChanged(location: Location) {
            onLocationChanged(location.latitude, location.longitude)
        }

        @Deprecated("Deprecated in Android API 29")
        override fun onStatusChanged(provider: String?, status: Int, extras: Bundle?) {}
        override fun onProviderEnabled(provider: String) {}
        override fun onProviderDisabled(provider: String) {}
    }

    private var started = false

    fun hasLocationPermission(): Boolean {
        val fine = ContextCompat.checkSelfPermission(
            context,
            Manifest.permission.ACCESS_FINE_LOCATION,
        ) == PackageManager.PERMISSION_GRANTED
        val coarse = ContextCompat.checkSelfPermission(
            context,
            Manifest.permission.ACCESS_COARSE_LOCATION,
        ) == PackageManager.PERMISSION_GRANTED
        return fine || coarse
    }

    @SuppressLint("MissingPermission")
    fun start() {
        if (started || !hasLocationPermission()) return
        started = true

        val providers = listOf(LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER)
        var bestLast: Location? = null
        for (p in providers) {
            runCatching {
                if (locationManager.isProviderEnabled(p)) {
                    val last = locationManager.getLastKnownLocation(p)
                    if (last != null && (bestLast == null || last.time > bestLast!!.time)) {
                        bestLast = last
                    }
                    locationManager.requestLocationUpdates(p, 5000L, 15f, listener, Looper.getMainLooper())
                }
            }
        }
        bestLast?.let { onLocationChanged(it.latitude, it.longitude) }
    }

    fun stop() {
        if (!started) return
        started = false
        runCatching { locationManager.removeUpdates(listener) }
    }
}

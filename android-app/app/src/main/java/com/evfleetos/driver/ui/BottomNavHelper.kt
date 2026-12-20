package com.evfleetos.driver.ui

import android.app.Activity
import android.content.Intent
import com.google.android.material.bottomnavigation.BottomNavigationView
import com.evfleetos.driver.R

object BottomNavHelper {
    fun setup(activity: Activity, nav: BottomNavigationView, selectedItemId: Int) {
        nav.setOnItemSelectedListener(null)
        nav.selectedItemId = selectedItemId
        nav.setOnItemSelectedListener { item ->
            if (item.itemId == selectedItemId) return@setOnItemSelectedListener true
            val targetCls = when (item.itemId) {
                R.id.nav_home -> MainActivity::class.java
                R.id.nav_battery -> BatteryTelemetryActivity::class.java
                R.id.nav_charging -> SmartChargingActivity::class.java
                R.id.nav_outbox -> OutboxActivity::class.java
                else -> null
            } ?: return@setOnItemSelectedListener false

            val intent = Intent(activity, targetCls).apply {
                addFlags(Intent.FLAG_ACTIVITY_REORDER_TO_FRONT or Intent.FLAG_ACTIVITY_NO_ANIMATION)
            }
            activity.startActivity(intent)
            @Suppress("DEPRECATION")
            activity.overridePendingTransition(0, 0)
            true
        }
    }
}

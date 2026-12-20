package com.evfleetos.driver.data.prefs

import android.content.Context
import com.evfleetos.driver.BuildConfig

class SessionPrefs(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("evfleetos_session", Context.MODE_PRIVATE)

    fun saveSession(token: String, driverId: Int, driverEmail: String, baseUrl: String) {
        prefs.edit()
            .putString(KEY_TOKEN, token)
            .putInt(KEY_DRIVER_ID, driverId)
            .putString(KEY_EMAIL, driverEmail)
            .putString(KEY_BASE_URL, baseUrl)
            .apply()
    }

    fun getToken(): String? = prefs.getString(KEY_TOKEN, null)
    fun getDriverId(): Int = prefs.getInt(KEY_DRIVER_ID, -1)
    fun getEmail(): String = prefs.getString(KEY_EMAIL, "") ?: ""
    fun getBaseUrl(): String = prefs.getString(KEY_BASE_URL, BuildConfig.DEFAULT_API_BASE_URL)
        ?: BuildConfig.DEFAULT_API_BASE_URL

    fun setBaseUrl(url: String) {
        prefs.edit().putString(KEY_BASE_URL, url).apply()
    }

    fun clearSession() {
        val savedUrl = getBaseUrl()
        prefs.edit().clear().putString(KEY_BASE_URL, savedUrl).apply()
    }

    companion object {
        private const val KEY_TOKEN = "jwt_token"
        private const val KEY_DRIVER_ID = "driver_id"
        private const val KEY_EMAIL = "driver_email"
        private const val KEY_BASE_URL = "api_base_url"
    }
}

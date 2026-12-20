package com.evfleetos.driver.data.remote

import com.evfleetos.driver.data.prefs.SessionPrefs
import okhttp3.OkHttpClient
import retrofit2.Retrofit
import retrofit2.converter.gson.GsonConverterFactory
import java.util.concurrent.TimeUnit

object RetrofitClient {
    fun create(prefs: SessionPrefs): FleetApiService {
        val rawBase = prefs.getBaseUrl().trim().let { if (it.endsWith("/")) it else "$it/" }
        val okHttp = OkHttpClient.Builder()
            .connectTimeout(8, TimeUnit.SECONDS)
            .readTimeout(12, TimeUnit.SECONDS)
            .writeTimeout(12, TimeUnit.SECONDS)
            .addInterceptor { chain ->
                val token = prefs.getToken()
                val reqBuilder = chain.request().newBuilder()
                if (!token.isNullOrBlank()) {
                    reqBuilder.addHeader("Authorization", "Bearer $token")
                }
                chain.proceed(reqBuilder.build())
            }
            .build()

        return Retrofit.Builder()
            .baseUrl(rawBase)
            .client(okHttp)
            .addConverterFactory(GsonConverterFactory.create())
            .build()
            .create(FleetApiService::class.java)
    }
}

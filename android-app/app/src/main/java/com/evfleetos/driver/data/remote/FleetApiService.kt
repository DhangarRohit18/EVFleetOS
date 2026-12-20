package com.evfleetos.driver.data.remote

import com.evfleetos.driver.data.remote.dto.DeliveryDto
import com.evfleetos.driver.data.remote.dto.LoginRequestDto
import com.evfleetos.driver.data.remote.dto.LoginResponseDto
import com.evfleetos.driver.data.remote.dto.OfflineSyncBatchRequestDto
import com.evfleetos.driver.data.remote.dto.OfflineSyncBatchResponseDto
import com.evfleetos.driver.data.remote.dto.PublicKeyResponseDto
import com.evfleetos.driver.data.remote.dto.RouteMatrixDto
import com.evfleetos.driver.data.remote.dto.StationDto
import com.evfleetos.driver.data.remote.dto.TelemetryPingRequestDto
import com.evfleetos.driver.data.remote.dto.VehicleDto
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.Query

interface FleetApiService {
    @POST("auth/login")
    suspend fun login(@Body body: LoginRequestDto): LoginResponseDto

    @GET("crypto/public-key")
    suspend fun getPublicKey(): PublicKeyResponseDto

    @GET("vehicles")
    suspend fun getVehicles(): List<VehicleDto>

    @GET("deliveries")
    suspend fun getDeliveries(
        @Query("assigned_driver_id") assignedDriverId: Int,
    ): List<DeliveryDto>

    @GET("stations")
    suspend fun getStations(): List<StationDto>

    @GET("route-matrix/cached")
    suspend fun getCachedRouteMatrix(
        @Query("limit") limit: Int = 300,
    ): List<RouteMatrixDto>

    @POST("sync/events")
    suspend fun syncOfflineEvents(
        @Body body: OfflineSyncBatchRequestDto,
    ): OfflineSyncBatchResponseDto

    @POST("vehicles/telemetry-ping")
    suspend fun sendTelemetryPing(
        @Body body: TelemetryPingRequestDto,
    ): VehicleDto
}

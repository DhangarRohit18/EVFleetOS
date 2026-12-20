package com.evfleetos.driver.worker

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import com.evfleetos.driver.data.repository.DriverRepository

class OutboxSyncWorker(
    appContext: Context,
    params: WorkerParameters,
) : CoroutineWorker(appContext, params) {

    override suspend fun doWork(): Result {
        val repo = DriverRepository(applicationContext)
        val outcome = repo.flushOutboxNow()
        return if (outcome.errorMessage != null) {
            Result.retry()
        } else {
            Result.success()
        }
    }
}

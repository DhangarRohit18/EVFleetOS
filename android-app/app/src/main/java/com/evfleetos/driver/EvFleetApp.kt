package com.evfleetos.driver

import android.app.Application
import com.evfleetos.driver.data.repository.DriverRepository
import org.bouncycastle.jce.provider.BouncyCastleProvider
import java.security.Security

class EvFleetApp : Application() {
    lateinit var repository: DriverRepository
        private set

    override fun onCreate() {
        super.onCreate()
        if (Security.getProvider("BC") == null) {
            Security.addProvider(BouncyCastleProvider())
        }
        repository = DriverRepository(this)
        repository.scheduleBackgroundSync()
    }
}

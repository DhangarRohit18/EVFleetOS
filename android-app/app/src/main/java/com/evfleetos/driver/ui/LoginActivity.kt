package com.evfleetos.driver.ui

import android.content.Intent
import android.os.Bundle
import android.view.View
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.lifecycleScope
import com.evfleetos.driver.EvFleetApp
import com.evfleetos.driver.data.prefs.SessionPrefs
import com.evfleetos.driver.databinding.ActivityLoginBinding
import kotlinx.coroutines.launch

class LoginActivity : AppCompatActivity() {
    private lateinit var binding: ActivityLoginBinding
    private lateinit var prefs: SessionPrefs

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityLoginBinding.inflate(layoutInflater)
        setContentView(binding.root)

        prefs = SessionPrefs(this)
        binding.etBaseUrl.setText(prefs.getBaseUrl())
        if (prefs.getEmail().isNotBlank()) {
            binding.etEmail.setText(prefs.getEmail())
        }

        val repo = (application as EvFleetApp).repository

        lifecycleScope.launch {
            val cached = repo.getCachedShift()
            if (cached != null) {
                binding.btnResumeOffline.visibility = View.VISIBLE
                binding.btnResumeOffline.text =
                    "Resume Offline Shift (${cached.regNumber} · ${cached.driverName})"
            }
        }

        binding.btnResumeOffline.setOnClickListener {
            startActivity(Intent(this, MainActivity::class.java))
            finish()
        }

        binding.btnLogin.setOnClickListener {
            val email = binding.etEmail.text.toString().trim()
            val password = binding.etPassword.text.toString()
            val baseUrl = binding.etBaseUrl.text.toString().trim()

            if (email.isBlank() || password.isBlank() || baseUrl.isBlank()) {
                showError("Enter backend URL, email, and password.")
                return@setOnClickListener
            }

            binding.btnLogin.isEnabled = false
            binding.btnLogin.text = "Signing in & syncing shift..."
            binding.tvLoginError.visibility = View.GONE

            lifecycleScope.launch {
                try {
                    repo.loginAndSyncShift(email, password, baseUrl)
                    startActivity(Intent(this@LoginActivity, MainActivity::class.java))
                    finish()
                } catch (ex: Exception) {
                    showError(
                        "Login/Sync failed: ${ex.message ?: "Check backend URL or resume offline shift."}"
                    )
                    binding.btnLogin.isEnabled = true
                    binding.btnLogin.text = "Sign In & Sync Shift"
                }
            }
        }
    }

    private fun showError(msg: String) {
        binding.tvLoginError.text = msg
        binding.tvLoginError.visibility = View.VISIBLE
    }
}

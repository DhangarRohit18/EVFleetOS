package com.evfleetos.driver.ui

import android.os.Bundle
import android.view.View
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import androidx.recyclerview.widget.LinearLayoutManager
import com.evfleetos.driver.EvFleetApp
import com.evfleetos.driver.R
import com.evfleetos.driver.databinding.ActivityOutboxBinding
import kotlinx.coroutines.launch

class OutboxActivity : AppCompatActivity() {
    private lateinit var binding: ActivityOutboxBinding
    private val adapter = OutboxAdapter()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityOutboxBinding.inflate(layoutInflater)
        setContentView(binding.root)

        val repo = (application as EvFleetApp).repository
        binding.rvOutbox.layoutManager = LinearLayoutManager(this)
        binding.rvOutbox.adapter = adapter

        binding.btnOutboxBack.setOnClickListener { finish() }
        BottomNavHelper.setup(this, binding.bottomNav, R.id.nav_outbox)
        binding.btnForceFlush.setOnClickListener {
            lifecycleScope.launch {
                val res = repo.flushOutboxNow()
                val text = res.errorMessage ?: "Synced ${res.syncedCount}, Conflicts: ${res.conflictCount}"
                Toast.makeText(this@OutboxActivity, text, Toast.LENGTH_SHORT).show()
            }
        }

        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                repo.outboxFlow.collect { events ->
                    adapter.submitList(events)
                    binding.tvOutboxEmpty.visibility = if (events.isEmpty()) View.VISIBLE else View.GONE
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        BottomNavHelper.setup(this, binding.bottomNav, R.id.nav_outbox)
    }
}

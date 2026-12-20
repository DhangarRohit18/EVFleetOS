package com.evfleetos.driver.ui

import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.core.content.ContextCompat
import androidx.recyclerview.widget.RecyclerView
import com.evfleetos.driver.R
import com.evfleetos.driver.data.local.entity.OutboxEventEntity
import com.evfleetos.driver.databinding.ItemOutboxEventBinding

class OutboxAdapter : RecyclerView.Adapter<OutboxAdapter.VH>() {
    private var items: List<OutboxEventEntity> = emptyList()

    fun submitList(list: List<OutboxEventEntity>) {
        items = list
        notifyDataSetChanged()
    }

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH {
        val binding = ItemOutboxEventBinding.inflate(
            LayoutInflater.from(parent.context),
            parent,
            false,
        )
        return VH(binding)
    }

    override fun getItemCount(): Int = items.size

    override fun onBindViewHolder(holder: VH, position: Int) {
        holder.bind(items[position])
    }

    inner class VH(private val binding: ItemOutboxEventBinding) : RecyclerView.ViewHolder(binding.root) {
        fun bind(item: OutboxEventEntity) {
            val ctx = binding.root.context
            binding.tvOutboxEventType.text = item.eventType
            binding.tvOutboxStatus.text = item.syncStatus
            binding.tvOutboxMeta.text =
                "Key: ${item.idempotencyKey.take(8)}... · Retries: ${item.retryCount} · ${item.deviceTimestampIso}"

            val color = when (item.syncStatus) {
                OutboxEventEntity.STATUS_SYNCED -> R.color.emerald_solid
                OutboxEventEntity.STATUS_CONFLICT -> R.color.rose_solid
                OutboxEventEntity.STATUS_SYNCING -> R.color.blue_solid
                else -> R.color.amber_solid
            }
            binding.tvOutboxStatus.setTextColor(ContextCompat.getColor(ctx, color))

            if (!item.conflictDetail.isNullOrBlank()) {
                binding.tvOutboxConflict.visibility = View.VISIBLE
                binding.tvOutboxConflict.text = "Conflict: ${item.conflictDetail}"
            } else {
                binding.tvOutboxConflict.visibility = View.GONE
            }
        }
    }
}

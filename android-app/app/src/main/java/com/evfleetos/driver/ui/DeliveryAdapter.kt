package com.evfleetos.driver.ui

import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.core.content.ContextCompat
import androidx.recyclerview.widget.RecyclerView
import com.evfleetos.driver.R
import com.evfleetos.driver.data.local.entity.CachedDeliveryEntity
import com.evfleetos.driver.databinding.ItemDeliveryBinding

class DeliveryAdapter(
    private val onPrimaryAction: (CachedDeliveryEntity, String) -> Unit,
    private val onReportDelay: (CachedDeliveryEntity) -> Unit,
) : RecyclerView.Adapter<DeliveryAdapter.VH>() {

    private var items: List<CachedDeliveryEntity> = emptyList()

    fun submitList(list: List<CachedDeliveryEntity>) {
        items = list
        notifyDataSetChanged()
    }

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): VH {
        val binding = ItemDeliveryBinding.inflate(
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

    inner class VH(private val binding: ItemDeliveryBinding) : RecyclerView.ViewHolder(binding.root) {
        fun bind(item: CachedDeliveryEntity) {
            val ctx = binding.root.context
            binding.tvOrderCode.text = item.orderCode
            binding.tvStageBadge.text = item.localStage
            binding.tvRouteAddresses.text = "${item.pickupAddress} → ${item.dropAddress}"
            binding.tvDeliverySpecs.text =
                "${item.distanceKm} km · ${item.payloadKg.toInt()} kg · Priority: ${item.priority}"

            if (item.hasConflict && !item.conflictMessage.isNullOrBlank()) {
                binding.tvConflictBanner.visibility = View.VISIBLE
                binding.tvConflictBanner.text = "SYNC CONFLICT: ${item.conflictMessage}"
            } else {
                binding.tvConflictBanner.visibility = View.GONE
            }

            val stageColor = when (item.localStage) {
                "COMPLETED" -> R.color.emerald_solid
                "DELAYED" -> R.color.rose_solid
                "IN_PROGRESS", "ARRIVED" -> R.color.cyan_solid
                else -> R.color.amber_solid
            }
            binding.tvStageBadge.setTextColor(ContextCompat.getColor(ctx, stageColor))

            val (btnText, nextStage, enabled) = when (item.localStage) {
                "PENDING", "ASSIGNED" -> Triple("Accept", "ACCEPTED", true)
                "ACCEPTED" -> Triple("Start Trip", "IN_PROGRESS", true)
                "IN_PROGRESS" -> Triple("Arrived", "ARRIVED", true)
                "ARRIVED" -> Triple("Complete Delivery", "COMPLETED", true)
                "COMPLETED" -> Triple("Completed ✓", "COMPLETED", false)
                "DELAYED" -> Triple("Resume / Arrived", "ARRIVED", true)
                else -> Triple("Accept", "ACCEPTED", true)
            }

            binding.btnPrimaryAction.text = btnText
            binding.btnPrimaryAction.isEnabled = enabled
            binding.btnPrimaryAction.setOnClickListener {
                if (enabled) onPrimaryAction(item, nextStage)
            }

            val canDelay = item.localStage != "COMPLETED" && item.localStage != "DELAYED"
            binding.btnReportDelay.isEnabled = canDelay
            binding.btnReportDelay.setOnClickListener {
                if (canDelay) onReportDelay(item)
            }
        }
    }
}

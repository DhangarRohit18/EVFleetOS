package com.evfleetos.driver.ui

import android.Manifest
import android.app.AlertDialog
import android.content.pm.PackageManager
import android.os.Bundle
import android.widget.EditText
import androidx.activity.result.contract.ActivityResultContracts
import androidx.annotation.OptIn
import androidx.appcompat.app.AppCompatActivity
import androidx.camera.core.CameraSelector
import androidx.camera.core.ExperimentalGetImage
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import com.evfleetos.driver.EvFleetApp
import com.evfleetos.driver.R
import com.evfleetos.driver.crypto.QrVerifyResult
import com.evfleetos.driver.databinding.ActivityQrScannerBinding
import com.google.mlkit.vision.barcode.BarcodeScanner
import com.google.mlkit.vision.barcode.BarcodeScannerOptions
import com.google.mlkit.vision.barcode.BarcodeScanning
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.common.InputImage
import kotlinx.coroutines.launch
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

class QrScannerActivity : AppCompatActivity() {
    private lateinit var binding: ActivityQrScannerBinding
    private lateinit var cameraExecutor: ExecutorService
    private lateinit var barcodeScanner: BarcodeScanner
    private var handlingScan = false

    private val requestCameraPermission = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            startCamera()
        } else {
            binding.tvScanStatus.setBackgroundColor(getColor(R.color.amber_bg))
            binding.tvScanStatus.text =
                "Camera permission denied. Use 'Paste / Test Signed QR JSON' below."
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        binding = ActivityQrScannerBinding.inflate(layoutInflater)
        setContentView(binding.root)

        cameraExecutor = Executors.newSingleThreadExecutor()
        val options = BarcodeScannerOptions.Builder()
            .setBarcodeFormats(Barcode.FORMAT_QR_CODE)
            .build()
        barcodeScanner = BarcodeScanning.getClient(options)

        binding.btnCloseScanner.setOnClickListener { finish() }
        binding.btnManualQrJson.setOnClickListener { showManualQrInputDialog() }

        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CAMERA) ==
            PackageManager.PERMISSION_GRANTED
        ) {
            startCamera()
        } else {
            requestCameraPermission.launch(Manifest.permission.CAMERA)
        }
    }

    private fun startCamera() {
        val providerFuture = ProcessCameraProvider.getInstance(this)
        providerFuture.addListener({
            val provider = providerFuture.get()
            val preview = Preview.Builder().build().also {
                it.surfaceProvider = binding.previewView.surfaceProvider
            }
            val analysis = ImageAnalysis.Builder()
                .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                .build()
                .also {
                    it.setAnalyzer(cameraExecutor) { imageProxy ->
                        processFrame(imageProxy)
                    }
                }
            try {
                provider.unbindAll()
                provider.bindToLifecycle(
                    this,
                    CameraSelector.DEFAULT_BACK_CAMERA,
                    preview,
                    analysis,
                )
            } catch (ex: Exception) {
                binding.tvScanStatus.text = "Camera unavailable: ${ex.message}"
            }
        }, ContextCompat.getMainExecutor(this))
    }

    @OptIn(ExperimentalGetImage::class)
    private fun processFrame(imageProxy: ImageProxy) {
        val mediaImage = imageProxy.image
        if (mediaImage == null || handlingScan) {
            imageProxy.close()
            return
        }
        val inputImage = InputImage.fromMediaImage(mediaImage, imageProxy.imageInfo.rotationDegrees)
        barcodeScanner.process(inputImage)
            .addOnSuccessListener { barcodes ->
                val rawValue = barcodes.firstOrNull()?.rawValue
                if (!rawValue.isNullOrBlank() && !handlingScan) {
                    handlingScan = true
                    verifyScannedQr(rawValue)
                }
            }
            .addOnCompleteListener {
                imageProxy.close()
            }
    }

    private fun verifyScannedQr(rawJson: String) {
        val repo = (application as EvFleetApp).repository
        lifecycleScope.launch {
            when (val res = repo.verifyAndRecordQrOffline(rawJson)) {
                is QrVerifyResult.Valid -> {
                    binding.tvScanStatus.setBackgroundColor(getColor(R.color.emerald_bg))
                    val summary = if (res.qrType == "VEH") {
                        "VERIFIED OFFLINE ✓ Vehicle ${res.fields["reg"]} unlocked & queued."
                    } else {
                        "VERIFIED OFFLINE ✓ Bay ${res.fields["station_id"]} Port #${res.fields["port"]} " +
                            "(${res.fields["charger_type"]} ${res.fields["max_kw"]} kW) logged."
                    }
                    binding.tvScanStatus.text = summary
                    binding.tvScanStatus.postDelayed({ finish() }, 1400)
                }
                is QrVerifyResult.Rejected -> {
                    binding.tvScanStatus.setBackgroundColor(getColor(R.color.rose_bg))
                    binding.tvScanStatus.text = "REJECTED ✗ ${res.reason}"
                    binding.tvScanStatus.postDelayed({ handlingScan = false }, 2000)
                }
            }
        }
    }

    private fun showManualQrInputDialog() {
        val input = EditText(this).apply {
            hint = "{\"type\":\"VEH\",...,\"sig\":\"...\"}"
            minLines = 3
        }
        AlertDialog.Builder(this)
            .setTitle("Verify Signed QR Payload Offline")
            .setMessage("Paste compact JSON from /qr/generate to verify Ed25519 signature in Airplane Mode.")
            .setView(input)
            .setPositiveButton("Verify") { _, _ ->
                val txt = input.text.toString().trim()
                if (txt.isNotBlank()) {
                    handlingScan = true
                    verifyScannedQr(txt)
                }
            }
            .setNegativeButton("Cancel", null)
            .show()
    }

    override fun onDestroy() {
        super.onDestroy()
        cameraExecutor.shutdown()
        barcodeScanner.close()
    }
}

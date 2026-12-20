package com.evfleetos.driver.crypto

import org.bouncycastle.crypto.generators.Ed25519KeyPairGenerator
import org.bouncycastle.crypto.params.Ed25519KeyGenerationParameters
import org.bouncycastle.crypto.params.Ed25519PrivateKeyParameters
import org.bouncycastle.crypto.params.Ed25519PublicKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.nio.charset.StandardCharsets
import java.security.SecureRandom
import java.util.Base64

class Ed25519QrVerifierTest {

    private fun generateKeyPair(): Pair<Ed25519PrivateKeyParameters, String> {
        val gen = Ed25519KeyPairGenerator()
        gen.init(Ed25519KeyGenerationParameters(SecureRandom()))
        val kp = gen.generateKeyPair()
        val priv = kp.private as Ed25519PrivateKeyParameters
        val pub = kp.public as Ed25519PublicKeyParameters
        return priv to Base64.getEncoder().encodeToString(pub.encoded)
    }

    private fun signCanonical(priv: Ed25519PrivateKeyParameters, canonicalUnsigned: String): String {
        val bytes = canonicalUnsigned.toByteArray(StandardCharsets.UTF_8)
        val signer = Ed25519Signer()
        signer.init(true, priv)
        signer.update(bytes, 0, bytes.size)
        return Base64.getEncoder().encodeToString(signer.generateSignature())
    }

    @Test
    fun validVehicleAndBayQrsVerifyOfflineEvenWithDecimalFloats() {
        val (priv, pubB64) = generateKeyPair()
        val futureExp = 1_900_000_000L

        val vehUnsigned =
            """{"cap_kwh":30.0,"exp":$futureExp,"id":"EV-01","reg":"KA-01-EV-1001","type":"VEH","wh_km":180.0}"""
        val vehSig = signCanonical(priv, vehUnsigned)
        val vehSigned =
            """{"cap_kwh":30.0,"exp":$futureExp,"id":"EV-01","reg":"KA-01-EV-1001","sig":"$vehSig","type":"VEH","wh_km":180.0}"""

        val vRes = Ed25519QrVerifier.verify(vehSigned, pubB64, nowEpochSeconds = 1_800_000_000L)
        assertTrue(vRes is QrVerifyResult.Valid)
        assertEquals("VEH", (vRes as QrVerifyResult.Valid).qrType)
        assertEquals("KA-01-EV-1001", vRes.fields["reg"])

        val bayUnsigned =
            """{"charger_type":"AC","exp":$futureExp,"max_kw":22.0,"port":2,"station_id":"CS-DEPOT","type":"BAY"}"""
        val baySig = signCanonical(priv, bayUnsigned)
        val baySigned =
            """{"charger_type":"AC","exp":$futureExp,"max_kw":22.0,"port":2,"sig":"$baySig","station_id":"CS-DEPOT","type":"BAY"}"""

        val bRes = Ed25519QrVerifier.verify(baySigned, pubB64, nowEpochSeconds = 1_800_000_000L)
        assertTrue(bRes is QrVerifyResult.Valid)
        assertEquals("BAY", (bRes as QrVerifyResult.Valid).qrType)
        assertEquals(2L, bRes.fields["port"])
    }

    @Test
    fun tamperedPayloadExpiredOrWrongKeyAreRejected() {
        val (priv, pubB64) = generateKeyPair()
        val (_, wrongPubB64) = generateKeyPair()
        val futureExp = 1_900_000_000L

        val vehUnsigned =
            """{"cap_kwh":30.0,"exp":$futureExp,"id":"EV-01","reg":"KA-01-EV-1001","type":"VEH","wh_km":180.0}"""
        val vehSig = signCanonical(priv, vehUnsigned)

        // 1. Tampered cap_kwh
        val tampered =
            """{"cap_kwh":99.0,"exp":$futureExp,"id":"EV-01","reg":"KA-01-EV-1001","sig":"$vehSig","type":"VEH","wh_km":180.0}"""
        val rTamper = Ed25519QrVerifier.verify(tampered, pubB64, nowEpochSeconds = 1_800_000_000L)
        assertTrue(rTamper is QrVerifyResult.Rejected)

        // 2. Wrong public key
        val validSigned =
            """{"cap_kwh":30.0,"exp":$futureExp,"id":"EV-01","reg":"KA-01-EV-1001","sig":"$vehSig","type":"VEH","wh_km":180.0}"""
        val rWrongKey = Ed25519QrVerifier.verify(validSigned, wrongPubB64, nowEpochSeconds = 1_800_000_000L)
        assertTrue(rWrongKey is QrVerifyResult.Rejected)

        // 3. Expired QR
        val rExpired = Ed25519QrVerifier.verify(validSigned, pubB64, nowEpochSeconds = 1_950_000_000L)
        assertTrue(rExpired is QrVerifyResult.Rejected)
        assertTrue((rExpired as QrVerifyResult.Rejected).reason.contains("EXPIRED"))

        // 4. Unsigned QR
        val unsignedOnly =
            """{"cap_kwh":30.0,"exp":$futureExp,"id":"EV-01","reg":"KA-01-EV-1001","type":"VEH","wh_km":180.0}"""
        assertTrue(Ed25519QrVerifier.verify(unsignedOnly, pubB64) is QrVerifyResult.Rejected)
    }
}

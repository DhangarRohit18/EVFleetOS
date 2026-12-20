package com.evfleetos.driver.crypto

import org.bouncycastle.crypto.params.Ed25519PublicKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer
import java.nio.charset.StandardCharsets
import java.util.Base64
import java.util.TreeMap

sealed class QrVerifyResult {
    data class Valid(
        val qrType: String,
        val rawJson: String,
        val signatureB64: String,
        val fields: Map<String, Any?>,
    ) : QrVerifyResult()

    data class Rejected(val reason: String) : QrVerifyResult()
}

/**
 * Pure-offline Ed25519 QR verifier matching EV FleetOS backend canonical JSON signing:
 * - Preserves exact JSON numeric lexemes (e.g. "30.0" vs "2") while sorting keys lexicographically.
 * - Verifies Ed25519 signature against cached 32-byte raw Base64 public key.
 * - Validates expiration timestamp and required VEH / BAY fields.
 */
object Ed25519QrVerifier {

    fun verify(
        rawQrJson: String,
        publicKeyB64: String,
        nowEpochSeconds: Long = System.currentTimeMillis() / 1000L,
    ): QrVerifyResult {
        if (publicKeyB64.isBlank()) {
            return QrVerifyResult.Rejected("Missing cached Ed25519 public key. Sync shift online first.")
        }

        val pubKeyBytes = try {
            Base64.getDecoder().decode(publicKeyB64.trim())
        } catch (_: IllegalArgumentException) {
            return QrVerifyResult.Rejected("Malformed cached Ed25519 public key.")
        }
        if (pubKeyBytes.size != 32) {
            return QrVerifyResult.Rejected("Invalid Ed25519 public key length (${pubKeyBytes.size} bytes).")
        }

        val astRoot = try {
            CanonicalJson.parseObject(rawQrJson)
        } catch (e: IllegalArgumentException) {
            return QrVerifyResult.Rejected(e.message ?: "QR payload is not a valid JSON object.")
        }

        val sigNode = astRoot.entries["sig"] as? CanonicalJson.Node.Str
            ?: return QrVerifyResult.Rejected("Missing Ed25519 signature ('sig') in QR payload.")
        val sigB64 = sigNode.value.trim()
        val sigBytes = try {
            Base64.getDecoder().decode(sigB64)
        } catch (_: IllegalArgumentException) {
            return QrVerifyResult.Rejected("Malformed Base64 signature in QR.")
        }
        if (sigBytes.size != 64) {
            return QrVerifyResult.Rejected("Invalid Ed25519 signature length.")
        }

        val unsignedMap = TreeMap<String, CanonicalJson.Node>()
        for ((k, v) in astRoot.entries) {
            if (k != "sig") {
                unsignedMap[k] = v
            }
        }
        val canonicalBytes = CanonicalJson.serialize(CanonicalJson.Node.Obj(unsignedMap))
            .toByteArray(StandardCharsets.UTF_8)

        val verified = try {
            val pubParams = Ed25519PublicKeyParameters(pubKeyBytes, 0)
            val verifier = Ed25519Signer()
            verifier.init(false, pubParams)
            verifier.update(canonicalBytes, 0, canonicalBytes.size)
            verifier.verifySignature(sigBytes)
        } catch (_: Exception) {
            false
        }

        if (!verified) {
            return QrVerifyResult.Rejected("TAMPERED OR UNTRUSTED QR: Ed25519 signature check failed.")
        }

        val expNode = astRoot.entries["exp"] as? CanonicalJson.Node.Num
            ?: return QrVerifyResult.Rejected("Missing expiration ('exp') in QR payload.")
        val expSec = expNode.raw.toDoubleOrNull()?.toLong()
            ?: return QrVerifyResult.Rejected("Malformed 'exp' timestamp in QR payload.")
        if (expSec < nowEpochSeconds) {
            return QrVerifyResult.Rejected("EXPIRED QR: Pass expired at epoch $expSec.")
        }

        val typeNode = astRoot.entries["type"] as? CanonicalJson.Node.Str
            ?: return QrVerifyResult.Rejected("Missing QR 'type' field.")
        val qrType = typeNode.value.uppercase()

        val plainFields = CanonicalJson.toPlainMap(astRoot)
        when (qrType) {
            "VEH" -> {
                if (!plainFields.containsKey("id") || !plainFields.containsKey("reg")) {
                    return QrVerifyResult.Rejected("Vehicle QR missing required 'id' or 'reg' field.")
                }
            }
            "BAY" -> {
                if (!plainFields.containsKey("station_id") || !plainFields.containsKey("port")) {
                    return QrVerifyResult.Rejected("Charger Bay QR missing 'station_id' or 'port'.")
                }
            }
            else -> return QrVerifyResult.Rejected("Unsupported QR type '$qrType'.")
        }

        return QrVerifyResult.Valid(
            qrType = qrType,
            rawJson = rawQrJson.trim(),
            signatureB64 = sigB64,
            fields = plainFields,
        )
    }
}

/**
 * Minimal RFC-8259 parser & canonical serializer preserving exact numeric lexemes
 * so floating point formatting matches Python's json.dumps(sort_keys=True, separators=(",", ":")).
 */
private object CanonicalJson {
    sealed class Node {
        data class Obj(val entries: TreeMap<String, Node>) : Node()
        data class Arr(val items: List<Node>) : Node()
        data class Str(val value: String) : Node()
        data class Num(val raw: String) : Node()
        data class Bool(val value: Boolean) : Node()
        data object Null : Node()
    }

    fun parseObject(input: String): Node.Obj {
        val parser = Parser(input)
        val root = parser.parseValue()
        parser.skipWhitespace()
        if (!parser.eof()) {
            throw IllegalArgumentException("Unexpected trailing characters in QR JSON.")
        }
        return root as? Node.Obj
            ?: throw IllegalArgumentException("QR payload must be a JSON object.")
    }

    fun toPlainMap(obj: Node.Obj): Map<String, Any?> {
        val out = LinkedHashMap<String, Any?>()
        for ((k, v) in obj.entries) {
            out[k] = toPlain(v)
        }
        return out
    }

    private fun toPlain(node: Node): Any? = when (node) {
        is Node.Obj -> toPlainMap(node)
        is Node.Arr -> node.items.map { toPlain(it) }
        is Node.Str -> node.value
        is Node.Num -> if (node.raw.contains('.') || node.raw.contains('e') || node.raw.contains('E')) {
            node.raw.toDouble()
        } else {
            node.raw.toLong()
        }
        is Node.Bool -> node.value
        Node.Null -> null
    }

    fun serialize(node: Node): String = when (node) {
        is Node.Obj -> buildString {
            append('{')
            var first = true
            for ((k, v) in node.entries) {
                if (!first) append(',')
                first = false
                appendEscaped(k)
                append(':')
                append(serialize(v))
            }
            append('}')
        }
        is Node.Arr -> buildString {
            append('[')
            node.items.forEachIndexed { idx, item ->
                if (idx > 0) append(',')
                append(serialize(item))
            }
            append(']')
        }
        is Node.Str -> buildString { appendEscaped(node.value) }
        is Node.Num -> node.raw
        is Node.Bool -> if (node.value) "true" else "false"
        Node.Null -> "null"
    }

    private fun StringBuilder.appendEscaped(s: String) {
        append('"')
        for (ch in s) {
            when (ch) {
                '"' -> append("\\\"")
                '\\' -> append("\\\\")
                '\b' -> append("\\b")
                '\u000C' -> append("\\f")
                '\n' -> append("\\n")
                '\r' -> append("\\r")
                '\t' -> append("\\t")
                else -> if (ch.code < 0x20) {
                    append(String.format("\\u%04x", ch.code))
                } else {
                    append(ch)
                }
            }
        }
        append('"')
    }

    private class Parser(private val src: String) {
        private var pos = 0

        fun eof(): Boolean = pos >= src.length

        fun skipWhitespace() {
            while (pos < src.length && src[pos].isWhitespace()) pos++
        }

        fun parseValue(): Node {
            skipWhitespace()
            if (eof()) throw IllegalArgumentException("Unexpected end of QR JSON.")
            return when (src[pos]) {
                '{' -> parseObj()
                '[' -> parseArr()
                '"' -> Node.Str(parseStr())
                't', 'f' -> parseBool()
                'n' -> parseNull()
                '-', in '0'..'9' -> parseNum()
                else -> throw IllegalArgumentException("Unexpected JSON token '${src[pos]}'.")
            }
        }

        private fun parseObj(): Node.Obj {
            pos++ // '{'
            skipWhitespace()
            val map = TreeMap<String, Node>()
            if (!eof() && src[pos] == '}') {
                pos++
                return Node.Obj(map)
            }
            while (true) {
                skipWhitespace()
                if (eof() || src[pos] != '"') throw IllegalArgumentException("Expected JSON object key.")
                val key = parseStr()
                skipWhitespace()
                if (eof() || src[pos] != ':') throw IllegalArgumentException("Expected ':' in JSON object.")
                pos++
                map[key] = parseValue()
                skipWhitespace()
                if (eof()) throw IllegalArgumentException("Unterminated JSON object.")
                when (src[pos]) {
                    ',' -> pos++
                    '}' -> {
                        pos++
                        return Node.Obj(map)
                    }
                    else -> throw IllegalArgumentException("Expected ',' or '}' in JSON object.")
                }
            }
        }

        private fun parseArr(): Node.Arr {
            pos++ // '['
            skipWhitespace()
            val items = ArrayList<Node>()
            if (!eof() && src[pos] == ']') {
                pos++
                return Node.Arr(items)
            }
            while (true) {
                items.add(parseValue())
                skipWhitespace()
                if (eof()) throw IllegalArgumentException("Unterminated JSON array.")
                when (src[pos]) {
                    ',' -> pos++
                    ']' -> {
                        pos++
                        return Node.Arr(items)
                    }
                    else -> throw IllegalArgumentException("Expected ',' or ']' in JSON array.")
                }
            }
        }

        private fun parseStr(): String {
            pos++ // '"'
            val sb = StringBuilder()
            while (pos < src.length) {
                val c = src[pos++]
                if (c == '"') return sb.toString()
                if (c == '\\') {
                    if (pos >= src.length) throw IllegalArgumentException("Invalid escape in JSON string.")
                    when (val esc = src[pos++]) {
                        '"' -> sb.append('"')
                        '\\' -> sb.append('\\')
                        '/' -> sb.append('/')
                        'b' -> sb.append('\b')
                        'f' -> sb.append('\u000C')
                        'n' -> sb.append('\n')
                        'r' -> sb.append('\r')
                        't' -> sb.append('\t')
                        'u' -> {
                            if (pos + 4 > src.length) throw IllegalArgumentException("Invalid unicode escape.")
                            val code = src.substring(pos, pos + 4).toInt(16)
                            sb.append(code.toChar())
                            pos += 4
                        }
                        else -> throw IllegalArgumentException("Unsupported escape '\\$esc'.")
                    }
                } else {
                    sb.append(c)
                }
            }
            throw IllegalArgumentException("Unterminated JSON string.")
        }

        private fun parseNum(): Node.Num {
            val start = pos
            if (src[pos] == '-') pos++
            while (pos < src.length && src[pos] in '0'..'9') pos++
            if (pos < src.length && src[pos] == '.') {
                pos++
                while (pos < src.length && src[pos] in '0'..'9') pos++
            }
            if (pos < src.length && (src[pos] == 'e' || src[pos] == 'E')) {
                pos++
                if (pos < src.length && (src[pos] == '+' || src[pos] == '-')) pos++
                while (pos < src.length && src[pos] in '0'..'9') pos++
            }
            return Node.Num(src.substring(start, pos))
        }

        private fun parseBool(): Node.Bool {
            return if (src.startsWith("true", pos)) {
                pos += 4
                Node.Bool(true)
            } else if (src.startsWith("false", pos)) {
                pos += 5
                Node.Bool(false)
            } else {
                throw IllegalArgumentException("Invalid boolean literal.")
            }
        }

        private fun parseNull(): Node.Null {
            if (src.startsWith("null", pos)) {
                pos += 4
                return Node.Null
            }
            throw IllegalArgumentException("Invalid null literal.")
        }
    }
}

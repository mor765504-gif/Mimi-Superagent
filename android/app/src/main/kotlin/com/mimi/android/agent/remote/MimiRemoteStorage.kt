package com.mimi.android.agent.remote

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.nio.charset.StandardCharsets
import java.security.KeyStore
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Abstraction for storing remote server config and sealed session credentials.
 * Never persists raw passwords; isolates state cleanly across account/server switches.
 */
interface MimiCredentialStore {
    val protectionDescription: String
    fun getOrCreateDeviceId(): String
    fun loadSavedBaseUrl(): String?
    fun saveBaseUrl(baseUrl: String)
    fun loadAuth(): RemoteSessionAuth?
    fun saveAuth(auth: RemoteSessionAuth)
    fun clearAuth()
    fun clearAllForAccountSwitch()
}

/**
 * Pure JVM in-memory store for deterministic unit testing and fallback safety
 * (never writes plaintext credentials to disk).
 */
class InMemoryCredentialStore(
    initialDeviceId: String = "android-test-${UUID.randomUUID().toString().take(8)}",
) : MimiCredentialStore {
    override val protectionDescription: String = "In-memory volatile store (no plaintext disk storage)"
    private var deviceId: String = initialDeviceId
    private var savedBaseUrl: String? = null
    private var savedAuth: RemoteSessionAuth? = null

    override fun getOrCreateDeviceId(): String = deviceId

    override fun loadSavedBaseUrl(): String? = savedBaseUrl

    override fun saveBaseUrl(baseUrl: String) {
        val clean = MimiRemoteUrlPolicy.sanitizeBaseUrl(baseUrl) ?: return
        if (savedBaseUrl != null && savedBaseUrl != clean) {
            // State isolation: switching servers immediately invalidates prior auth.
            savedAuth = null
        }
        savedBaseUrl = clean
    }

    override fun loadAuth(): RemoteSessionAuth? = savedAuth

    override fun saveAuth(auth: RemoteSessionAuth) {
        if (savedBaseUrl != null && savedBaseUrl != auth.baseUrl) {
            savedAuth = null
        }
        savedBaseUrl = auth.baseUrl
        savedAuth = auth
    }

    override fun clearAuth() {
        savedAuth = null
    }

    override fun clearAllForAccountSwitch() {
        savedAuth = null
    }
}

/**
 * AndroidKeyStore AES-256-GCM sealed storage for Mimi remote session tokens/cookies.
 *
 * - Encrypts secret tokens & session cookies with a hardware/Keystore-backed AES-256-GCM key
 *   (`mimi-remote-client-aes-gcm-v1`) using randomized IVs before persisting to `MODE_PRIVATE` prefs.
 * - Never writes plaintext secrets or user passwords to SharedPreferences.
 * - Companion biometric-gated operations continue to use `MimiKeystoreVault` directly.
 */
class AndroidKeystoreCredentialStore(context: Context) : MimiCredentialStore {
    private val appContext = context.applicationContext
    private val metaPrefs = appContext.getSharedPreferences(PREFS_META, Context.MODE_PRIVATE)
    private val sealedPrefs = appContext.getSharedPreferences(PREFS_SEALED, Context.MODE_PRIVATE)

    // Volatile fallback if Keystore is unavailable on an unusual device; never falls back to plaintext disk.
    @Volatile
    private var volatileAuth: RemoteSessionAuth? = null

    override val protectionDescription: String = "AndroidKeyStore AES-256-GCM (MimiKeystoreVault compatible)"

    override fun getOrCreateDeviceId(): String {
        val existing = metaPrefs.getString(KEY_DEVICE_ID, null)?.takeIf { it.isNotBlank() }
        if (existing != null) return existing
        val created = "android-" + UUID.randomUUID().toString().lowercase()
        metaPrefs.edit().putString(KEY_DEVICE_ID, created).apply()
        return created
    }

    override fun loadSavedBaseUrl(): String? {
        val raw = metaPrefs.getString(KEY_BASE_URL, null)
        return MimiRemoteUrlPolicy.sanitizeBaseUrl(raw)
    }

    override fun saveBaseUrl(baseUrl: String) {
        val clean = MimiRemoteUrlPolicy.sanitizeBaseUrl(baseUrl) ?: return
        val previous = loadSavedBaseUrl()
        if (previous != null && previous != clean) {
            clearAuth()
        }
        metaPrefs.edit().putString(KEY_BASE_URL, clean).apply()
    }

    override fun loadAuth(): RemoteSessionAuth? {
        volatileAuth?.let { return it }
        val baseUrl = loadSavedBaseUrl() ?: return null
        val modeName = metaPrefs.getString(KEY_AUTH_MODE, null) ?: return null
        val mode = runCatching { RemoteAuthMode.valueOf(modeName) }.getOrNull() ?: return null
        if (mode == RemoteAuthMode.NONE) return null

        val sealedSecret = sealedPrefs.getString(KEY_SEALED_SECRET, null) ?: return null
        val plainSecret = unsealString(sealedSecret) ?: return null
        val auth = RemoteSessionAuth(
            baseUrl = baseUrl,
            authMode = mode,
            token = if (mode == RemoteAuthMode.REMOTE_SESSION_TOKEN) plainSecret else null,
            tokenId = metaPrefs.getString(KEY_TOKEN_ID, null),
            cookiePair = if (mode == RemoteAuthMode.LOCAL_LOGIN_COOKIE) plainSecret else null,
            principal = metaPrefs.getString(KEY_PRINCIPAL, null),
            profile = metaPrefs.getString(KEY_PROFILE, null),
            deviceId = getOrCreateDeviceId(),
            deviceName = metaPrefs.getString(KEY_DEVICE_NAME, null) ?: "Mimi Android",
            expiresAt = metaPrefs.getString(KEY_EXPIRES_AT, null)?.toDoubleOrNull(),
        )
        volatileAuth = auth
        return auth
    }

    override fun saveAuth(auth: RemoteSessionAuth) {
        val cleanUrl = MimiRemoteUrlPolicy.sanitizeBaseUrl(auth.baseUrl) ?: return
        val previousUrl = loadSavedBaseUrl()
        if (previousUrl != null && previousUrl != cleanUrl) {
            clearAuth()
        }
        val secret = when (auth.authMode) {
            RemoteAuthMode.REMOTE_SESSION_TOKEN -> auth.token
            RemoteAuthMode.LOCAL_LOGIN_COOKIE -> auth.cookiePair
            RemoteAuthMode.NONE -> null
        }
        val normalized = auth.copy(baseUrl = cleanUrl)
        volatileAuth = normalized

        metaPrefs.edit()
            .putString(KEY_BASE_URL, cleanUrl)
            .putString(KEY_AUTH_MODE, normalized.authMode.name)
            .putString(KEY_TOKEN_ID, normalized.tokenId)
            .putString(KEY_PRINCIPAL, normalized.principal)
            .putString(KEY_PROFILE, normalized.profile)
            .putString(KEY_DEVICE_NAME, normalized.deviceName)
            .putString(KEY_EXPIRES_AT, normalized.expiresAt?.toString())
            .apply()

        if (!secret.isNullOrBlank()) {
            val sealed = sealString(secret)
            if (sealed != null) {
                sealedPrefs.edit().putString(KEY_SEALED_SECRET, sealed).commit()
            } else {
                // Never persist plaintext secrets if Keystore sealing fails.
                sealedPrefs.edit().remove(KEY_SEALED_SECRET).commit()
            }
        } else {
            sealedPrefs.edit().remove(KEY_SEALED_SECRET).commit()
        }
    }

    override fun clearAuth() {
        volatileAuth = null
        sealedPrefs.edit().clear().commit()
        metaPrefs.edit()
            .remove(KEY_AUTH_MODE)
            .remove(KEY_TOKEN_ID)
            .remove(KEY_PRINCIPAL)
            .remove(KEY_PROFILE)
            .remove(KEY_EXPIRES_AT)
            .commit()
    }

    override fun clearAllForAccountSwitch() {
        clearAuth()
    }

    private fun sealString(plaintext: String): String? = runCatching {
        val key = getOrCreateKey()
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, key)
        val iv = cipher.iv
        require(iv.size == IV_BYTES)
        val bytes = plaintext.toByteArray(StandardCharsets.UTF_8)
        val encrypted = try {
            cipher.doFinal(bytes)
        } finally {
            bytes.fill(0)
        }
        Base64.encodeToString(iv + encrypted, Base64.NO_WRAP)
    }.getOrNull()

    private fun unsealString(encoded: String): String? = runCatching {
        val raw = Base64.decode(encoded, Base64.NO_WRAP)
        if (raw.size <= IV_BYTES + TAG_BITS / 8) return null
        val iv = raw.copyOfRange(0, IV_BYTES)
        val ciphertext = raw.copyOfRange(IV_BYTES, raw.size)
        val key = getExistingKey() ?: return null
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(TAG_BITS, iv))
        val plain = cipher.doFinal(ciphertext)
        try {
            String(plain, StandardCharsets.UTF_8)
        } finally {
            plain.fill(0)
        }
    }.getOrNull()

    private fun getExistingKey(): SecretKey? = synchronized(keyLock) {
        val store = KeyStore.getInstance(KEYSTORE_PROVIDER).apply { load(null) }
        store.getKey(KEY_ALIAS, null) as? SecretKey
    }

    private fun getOrCreateKey(): SecretKey = synchronized(keyLock) {
        val store = KeyStore.getInstance(KEYSTORE_PROVIDER).apply { load(null) }
        val existing = store.getKey(KEY_ALIAS, null) as? SecretKey
        if (existing != null) return existing
        val spec = KeyGenParameterSpec.Builder(
            KEY_ALIAS,
            KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
        )
            .setKeySize(256)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setRandomizedEncryptionRequired(true)
            .build()
        KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE_PROVIDER)
            .apply { init(spec) }
            .generateKey()
    }

    companion object {
        private const val KEYSTORE_PROVIDER = "AndroidKeyStore"
        private const val KEY_ALIAS = "mimi-remote-client-aes-gcm-v1"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val IV_BYTES = 12
        private const val TAG_BITS = 128
        private val keyLock = Any()

        private const val PREFS_META = "mimi_remote_client_meta"
        private const val PREFS_SEALED = "mimi_remote_client_sealed"
        private const val KEY_DEVICE_ID = "device_id"
        private const val KEY_BASE_URL = "base_url"
        private const val KEY_AUTH_MODE = "auth_mode"
        private const val KEY_TOKEN_ID = "token_id"
        private const val KEY_PRINCIPAL = "principal"
        private const val KEY_PROFILE = "profile"
        private const val KEY_DEVICE_NAME = "device_name"
        private const val KEY_EXPIRES_AT = "expires_at"
        private const val KEY_SEALED_SECRET = "sealed_secret"
    }
}

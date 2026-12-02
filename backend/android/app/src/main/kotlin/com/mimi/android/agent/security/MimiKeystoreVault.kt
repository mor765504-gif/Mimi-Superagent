package com.mimi.android.agent.security

import android.app.Activity
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.os.CancellationSignal
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyInfo
import android.security.keystore.KeyProperties
import android.view.Window
import android.view.WindowManager
import androidx.annotation.MainThread
import com.mimi.android.agent.R
import java.security.GeneralSecurityException
import java.security.KeyStore
import java.security.ProviderException
import java.util.concurrent.CancellationException
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.GCMParameterSpec

/** One strong biometric approval per encryption or decryption operation. */
class MimiKeystoreVault(private val activity: Activity) {
    @MainThread
    fun encrypt(
        plaintext: ByteArray,
        cancellation: CancellationSignal,
        complete: (Result<ByteArray>) -> Unit,
    ) {
        val input = plaintext.copyOf()
        runApproved(Cipher.ENCRYPT_MODE, null, input, cancellation, complete)
    }

    @MainThread
    fun decrypt(
        sealed: ByteArray,
        cancellation: CancellationSignal,
        complete: (Result<ByteArray>) -> Unit,
    ) {
        if (sealed.size < IV_BYTES + TAG_BITS / 8) {
            complete(Result.failure(GeneralSecurityException("Invalid vault ciphertext")))
            return
        }
        runApproved(
            Cipher.DECRYPT_MODE,
            sealed.copyOfRange(0, IV_BYTES),
            sealed.copyOfRange(IV_BYTES, sealed.size),
            cancellation,
            complete,
        )
    }

    private fun runApproved(
        mode: Int,
        iv: ByteArray?,
        input: ByteArray,
        cancellation: CancellationSignal,
        complete: (Result<ByteArray>) -> Unit,
    ) {
        var completed = false
        fun finish(result: Result<ByteArray>) {
            if (completed) return
            completed = true
            input.fill(0)
            complete(result)
        }

        if (cancellation.isCanceled || activity.isFinishing || activity.isDestroyed) {
            finish(Result.failure(CancellationException("Vault approval cancelled")))
            return
        }

        protectWindow(activity.window)
        try {
            val key = loadHardwareKey(create = mode == Cipher.ENCRYPT_MODE)
            val cipher = Cipher.getInstance(TRANSFORMATION)
            if (iv == null) cipher.init(mode, key) else cipher.init(mode, key, GCMParameterSpec(TAG_BITS, iv))
            val executor = activity.mainExecutor
            val prompt = BiometricPrompt.Builder(activity)
                .setTitle(activity.getString(R.string.vault_approval_title))
                .setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG)
                .setNegativeButton(activity.getString(android.R.string.cancel), executor) { _, _ ->
                    finish(Result.failure(CancellationException("Vault approval cancelled")))
                }
                .build()

            prompt.authenticate(
                BiometricPrompt.CryptoObject(cipher),
                cancellation,
                executor,
                object : BiometricPrompt.AuthenticationCallback() {
                    override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                        if (completed || cancellation.isCanceled || activity.isFinishing || activity.isDestroyed ||
                            result.cryptoObject?.cipher !== cipher
                        ) {
                            finish(Result.failure(GeneralSecurityException("Vault operation was not approved")))
                            return
                        }
                        val output = try {
                            if (mode == Cipher.ENCRYPT_MODE && cipher.iv.size != IV_BYTES) {
                                throw GeneralSecurityException("Unexpected vault IV length")
                            }
                            val payload = cipher.doFinal(input)
                            Result.success(if (mode == Cipher.ENCRYPT_MODE) cipher.iv + payload else payload)
                        } catch (e: GeneralSecurityException) {
                            Result.failure(e)
                        } catch (e: ProviderException) {
                            Result.failure(e)
                        }
                        finish(output)
                    }

                    override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                        finish(Result.failure(GeneralSecurityException("Vault biometric error $errorCode")))
                    }
                },
            )
        } catch (e: Exception) {
            finish(Result.failure(e))
        }
    }

    private fun loadHardwareKey(create: Boolean): SecretKey = synchronized(keyLock) {
        val store = KeyStore.getInstance(PROVIDER).apply { load(null) }
        val existing = store.getKey(KEY_ALIAS, null)
        val key = when {
            existing is SecretKey -> existing
            existing != null || !create -> throw GeneralSecurityException("Vault key unavailable")
            else -> {
                val spec = KeyGenParameterSpec.Builder(
                    KEY_ALIAS,
                    KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
                )
                    .setKeySize(256)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setRandomizedEncryptionRequired(true)
                    .setUserAuthenticationRequired(true)
                    .setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG)
                    .setInvalidatedByBiometricEnrollment(true)
                    .build()
                KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, PROVIDER).apply { init(spec) }.generateKey()
            }
        }

        val info = SecretKeyFactory.getInstance(KeyProperties.KEY_ALGORITHM_AES, PROVIDER)
            .getKeySpec(key, KeyInfo::class.java) as KeyInfo
        val hardwareBacked = info.securityLevel == KeyProperties.SECURITY_LEVEL_TRUSTED_ENVIRONMENT ||
            info.securityLevel == KeyProperties.SECURITY_LEVEL_STRONGBOX
        if (!hardwareBacked || info.keySize != 256 || !info.isUserAuthenticationRequired ||
            !info.isUserAuthenticationRequirementEnforcedBySecureHardware ||
            info.userAuthenticationType != KeyProperties.AUTH_BIOMETRIC_STRONG ||
            info.userAuthenticationValidityDurationSeconds != -1
        ) {
            if (existing == null) store.deleteEntry(KEY_ALIAS)
            throw GeneralSecurityException("Hardware-backed biometric vault key unavailable")
        }
        key
    }

    companion object {
        private const val PROVIDER = "AndroidKeyStore"
        private const val KEY_ALIAS = "mimi-vault-aes-gcm-v1"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val IV_BYTES = 12
        private const val TAG_BITS = 128
        private val keyLock = Any()

        /** Call before sensitive content is attached to the window. */
        @MainThread
        fun protectWindow(window: Window) {
            window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        }
    }
}

package routor.src.data.token

import android.content.Context
import android.util.Base64
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.google.crypto.tink.Aead
import com.google.crypto.tink.RegistryConfiguration
import com.google.crypto.tink.aead.AeadConfig
import com.google.crypto.tink.aead.AesGcmKeyManager
import com.google.crypto.tink.integration.android.AndroidKeysetManager
import kotlinx.coroutines.flow.first
import java.nio.charset.StandardCharsets
import javax.inject.Singleton

private val Context.authDataStore by preferencesDataStore(name = "auth_prefs")

@Singleton
class TinkTokenStorage(
    private val context: Context,
) : TokenStorage {

    private val tokenKey = stringPreferencesKey("encrypted_bearer_token")

    private val aead: Aead by lazy {
        // Initialize Tink AEAD primitives and bind keyset to Android Keystore
        AeadConfig.register()
        AndroidKeysetManager.Builder()
            .withSharedPref(context.applicationContext, KEYSET_NAME, PREF_FILE_NAME)
            .withKeyTemplate(AesGcmKeyManager.aes256GcmTemplate())
            .withMasterKeyUri(MASTER_KEY_URI)
            .build()
            .keysetHandle
            .getPrimitive(RegistryConfiguration.get(), Aead::class.java)
    }

    override suspend fun getToken(): String? {
        val prefs = context.authDataStore.data.first()
        val encodedCiphertext = prefs[tokenKey] ?: return null

        return runCatching {
            val ciphertext = Base64.decode(encodedCiphertext, Base64.NO_WRAP)
            val decryptedBytes = aead.decrypt(ciphertext, ASSOCIATED_DATA)
            String(decryptedBytes, StandardCharsets.UTF_8)
        }.getOrElse {
            // Reset unreadable token entry if decryption fails
            clearToken()
            null
        }
    }

    override suspend fun saveToken(token: String) {
        val ciphertext = aead.encrypt(
            token.toByteArray(StandardCharsets.UTF_8),
            ASSOCIATED_DATA,
        )
        val encoded = Base64.encodeToString(ciphertext, Base64.NO_WRAP)
        context.authDataStore.edit { prefs ->
            prefs[tokenKey] = encoded
        }
    }

    override suspend fun clearToken() {
        context.authDataStore.edit { prefs ->
            prefs.remove(tokenKey)
        }
    }

    private companion object {
        const val KEYSET_NAME = "routor_auth_keyset"
        const val PREF_FILE_NAME = "routor_tink_keyset_prefs"
        const val MASTER_KEY_URI = "android-keystore://routor_master_key"
        val ASSOCIATED_DATA = "routor_bearer_token".toByteArray(StandardCharsets.UTF_8)
    }
}
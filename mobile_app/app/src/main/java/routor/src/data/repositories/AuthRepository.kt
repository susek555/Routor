package routor.src.data.repositories

import kotlinx.coroutines.CancellationException
import routor.src.data.token.SessionManager
import routor.src.network.api.AuthApi
import routor.src.network.api.types.auth.AuthRequest
import routor.src.network.api.types.auth.LogoutRequest
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class AuthRepository @Inject constructor(
    private val authApi: AuthApi,
    private val sessionManager: SessionManager,
) {
    val sessionState = sessionManager.sessionState

    suspend fun register(username: String, password: String) {
        val response = authApi.register(AuthRequest(username = username, password = password))
        sessionManager.onAuthenticated(response.token)
    }

    suspend fun login(username: String, password: String) {
        val response = authApi.login(AuthRequest(username = username, password = password))
        sessionManager.onAuthenticated(response.token)
    }

    suspend fun logout() {
        val currentToken = sessionManager.currentToken()

        try {
            if (!currentToken.isNullOrBlank()) {
                authApi.logout(LogoutRequest(token = currentToken))
            }
        } catch (e: CancellationException) {
            throw e
        } finally {
            // Always clear local session even if the server call fails or the device is offline
            sessionManager.onLoggedOut()
        }
    }
}
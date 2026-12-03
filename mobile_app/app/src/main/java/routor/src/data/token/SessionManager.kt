package routor.src.data.token

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class SessionManager @Inject constructor(
    private val tokenStorage: TokenStorage,
) {
    // Dedicated scope for initial session restoration without blocking the main thread
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    private val _sessionState = MutableStateFlow<SessionState>(SessionState.Loading)
    val sessionState: StateFlow<SessionState> = _sessionState.asStateFlow()

    init {
        scope.launch {
            restoreSession()
        }
    }

    suspend fun restoreSession() {
        val savedToken = tokenStorage.getToken()
        _sessionState.value = if (savedToken.isNullOrBlank()) {
            SessionState.Unauthenticated
        } else {
            SessionState.Authenticated(savedToken)
        }
    }

    suspend fun currentToken(): String? = tokenStorage.getToken()

    suspend fun onAuthenticated(token: String) {
        tokenStorage.saveToken(token)
        _sessionState.value = SessionState.Authenticated(token)
    }

    suspend fun onLoggedOut() {
        tokenStorage.clearToken()
        _sessionState.value = SessionState.Unauthenticated
    }
}
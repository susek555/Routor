package routor.src.screens.generations

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import routor.src.data.repositories.AuthRepository
import routor.src.data.token.SessionState
import javax.inject.Inject

@HiltViewModel
class AuthViewModel @Inject constructor(
    private val authRepository: AuthRepository,
) : ViewModel() {

    val sessionState: StateFlow<SessionState> = authRepository.sessionState

    private val _uiState = MutableStateFlow(AuthUiState())
    val uiState: StateFlow<AuthUiState> = _uiState.asStateFlow()

    fun onEvent(event: AuthEvent) {
        when (event) {
            is AuthEvent.UsernameChanged -> onUsernameChanged(event.username)
            is AuthEvent.PasswordChanged -> onPasswordChanged(event.password)
            is AuthEvent.ConfirmPasswordChanged -> onConfirmPasswordChanged(event.confirmPassword)
            is AuthEvent.ToggleMode -> toggleMode()
            is AuthEvent.Submit -> submit()
            is AuthEvent.Logout -> logout()
        }
    }

    private fun onUsernameChanged(value: String) {
        _uiState.update { it.copy(username = value, errorMessage = null) }
    }

    private fun onPasswordChanged(value: String) {
        _uiState.update { it.copy(password = value, errorMessage = null) }
    }

    private fun onConfirmPasswordChanged(value: String) {
        _uiState.update { it.copy(confirmPassword = value, errorMessage = null) }
    }

    private fun toggleMode() {
        _uiState.update {
            it.copy(
                isRegisterMode = !it.isRegisterMode,
                confirmPassword = "",
                errorMessage = null,
            )
        }
    }

    private fun submit() {
        val current = _uiState.value
        val trimmedUsername = current.username.trim()
        val rawPassword = current.password

        if (trimmedUsername.isBlank() || rawPassword.isBlank()) {
            _uiState.update { it.copy(errorMessage = "Username and password are required.") }
            return
        }

        if (current.isRegisterMode) {
            if (current.confirmPassword.isBlank()) {
                _uiState.update { it.copy(errorMessage = "Please confirm your password.") }
                return
            }
            if (rawPassword != current.confirmPassword) {
                _uiState.update { it.copy(errorMessage = "Passwords do not match.") }
                return
            }
        }

        if (current.isSubmitting) return

        viewModelScope.launch {
            _uiState.update { it.copy(isSubmitting = true, errorMessage = null) }
            try {
                if (current.isRegisterMode) {
                    authRepository.register(trimmedUsername, rawPassword)
                } else {
                    authRepository.login(trimmedUsername, rawPassword)
                }
                // Clear sensitive password fields after successful authentication
                _uiState.update {
                    it.copy(
                        password = "",
                        confirmPassword = "",
                        isSubmitting = false,
                    )
                }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val fallback = if (current.isRegisterMode) {
                    "Registration failed."
                } else {
                    "Sign in failed."
                }

                // TODO log it or display
                println(e.stackTraceToString())

                _uiState.update {
                    it.copy(
                        isSubmitting = false,
                        errorMessage = e.localizedMessage ?: fallback,
                    )
                }
            }
        }
    }

    private fun logout() {
        viewModelScope.launch {
            _uiState.update { it.copy(isSubmitting = true, errorMessage = null) }
            try {
                authRepository.logout()
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // Local session is already cleared in AuthRepository.logout()
            } finally {
                _uiState.update {
                    it.copy(
                        password = "",
                        confirmPassword = "",
                        isSubmitting = false,
                    )
                }
            }
        }
    }
}
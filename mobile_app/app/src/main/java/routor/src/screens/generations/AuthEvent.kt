package routor.src.screens.generations

sealed interface AuthEvent {
    data class UsernameChanged(val username: String) : AuthEvent
    data class PasswordChanged(val password: String) : AuthEvent
    data class ConfirmPasswordChanged(val confirmPassword: String) : AuthEvent
    data object ToggleMode : AuthEvent
    data object Submit : AuthEvent
    data object Logout : AuthEvent
}
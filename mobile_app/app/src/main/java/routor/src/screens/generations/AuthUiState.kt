package routor.src.screens.generations

data class AuthUiState(
    val username: String = "",
    val password: String = "",
    val confirmPassword: String = "",
    val isRegisterMode: Boolean = false,
    val isSubmitting: Boolean = false,
    val errorMessage: String? = null,
)
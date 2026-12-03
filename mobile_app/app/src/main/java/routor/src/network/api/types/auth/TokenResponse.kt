package routor.src.network.api.types.auth

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable
data class TokenResponse(
    val token: String,
    @SerialName("token_type")
    val tokenType: String = "bearer",
    @SerialName("expires_at")
    val expiresAt: String,
)
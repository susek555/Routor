package routor.src.network.api.types.auth

import kotlinx.serialization.Serializable

@Serializable
data class LogoutRequest(
    val token: String,
)
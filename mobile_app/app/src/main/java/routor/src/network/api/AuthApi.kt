package routor.src.network.api

import de.jensklingenberg.ktorfit.http.Body
import de.jensklingenberg.ktorfit.http.POST
import routor.src.network.api.types.auth.AuthRequest
import routor.src.network.api.types.auth.LogoutRequest
import routor.src.network.api.types.auth.TokenResponse

interface AuthApi {
    @POST("auth/register")
    suspend fun register(
        @Body request: AuthRequest,
    ): TokenResponse

    @POST("auth/login")
    suspend fun login(
        @Body request: AuthRequest,
    ): TokenResponse

    @POST("auth/logout")
    suspend fun logout(
        @Body request: LogoutRequest,
    )
}
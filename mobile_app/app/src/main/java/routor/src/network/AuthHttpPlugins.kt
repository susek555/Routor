package routor.src.network

import io.ktor.client.HttpClientConfig
import io.ktor.client.plugins.HttpResponseValidator
import io.ktor.client.plugins.api.createClientPlugin
import io.ktor.client.request.header
import io.ktor.client.statement.HttpResponse
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.encodedPath
import io.ktor.http.isSuccess
import kotlinx.serialization.json.Json
import routor.src.data.token.SessionManager
import routor.src.network.api.exceptions.toApiException

private val publicAuthPaths = setOf(
    "/auth/login",
    "/auth/register",
)

private fun isPublicAuthRequest(encodedPath: String): Boolean =
    publicAuthPaths.any { encodedPath.endsWith(it) }

internal fun HttpClientConfig<*>.installBearerAuth(
    sessionManager: SessionManager,
) {
    install(
        createClientPlugin("BearerAuthPlugin") {
            onRequest { request, _ ->
                // Skip attaching token to public auth endpoints
                if (isPublicAuthRequest(request.url.encodedPath)) {
                    return@onRequest
                }

                val token = sessionManager.currentToken()
                if (!token.isNullOrBlank() && !request.headers.contains(HttpHeaders.Authorization)) {
                    request.header(HttpHeaders.Authorization, "Bearer $token")
                }
            }
        },
    )
}

internal fun HttpClientConfig<*>.installResponseValidator(
    sessionManager: SessionManager,
    json: Json,
) {
    HttpResponseValidator {
        validateResponse { response: HttpResponse ->
            val path = response.call.request.url.encodedPath

            if (response.status == HttpStatusCode.SwitchingProtocols) {
                return@validateResponse
            }

            if (response.status == HttpStatusCode.Unauthorized && !isPublicAuthRequest(path)) {
                sessionManager.onLoggedOut()
            }

            if (!response.status.isSuccess()) {
                throw response.toApiException(json)
            }
        }
    }
}
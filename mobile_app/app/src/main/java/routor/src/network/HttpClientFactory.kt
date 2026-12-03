package routor.src.network

import io.ktor.client.HttpClient
import io.ktor.client.engine.cio.CIO
import io.ktor.client.plugins.HttpTimeout
import io.ktor.client.plugins.cache.HttpCache
import io.ktor.client.plugins.contentnegotiation.ContentNegotiation
import io.ktor.client.plugins.defaultRequest
import io.ktor.client.plugins.websocket.WebSockets
import io.ktor.http.ContentType
import io.ktor.http.contentType
import io.ktor.serialization.kotlinx.json.json
import kotlinx.serialization.json.Json
import routor.src.data.token.SessionManager

object HttpClientFactory {
    // TODO move it to config file
    const val BASE_HOST = "prepare-observations-elizabeth-indices.trycloudflare.com"
    const val BASE_HTTPS_URL = "https://$BASE_HOST/"
    const val BASE_WS_URL = "wss://$BASE_HOST/"

    fun create(sessionManager: SessionManager): HttpClient {
        return HttpClient(CIO) {
            install(ContentNegotiation) {
                json(
                    Json {
                        prettyPrint = true
                        ignoreUnknownKeys = true
                    },
                )
            }

            defaultRequest {
                contentType(ContentType.Application.Json)
            }

            install(HttpTimeout) {
                requestTimeoutMillis = 3000
            }

            install(HttpCache)
            install(WebSockets)

            // Attach Bearer token for protected endpoints and clear session on 401
            installBearerAuth(sessionManager)
            installUnauthorizedValidator(sessionManager)
        }
    }
}
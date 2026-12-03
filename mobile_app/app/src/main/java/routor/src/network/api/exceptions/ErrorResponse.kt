package routor.src.network.api.exceptions

import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

@Serializable
private data class ErrorResponse(
    val detail: String? = null,
)

suspend fun HttpResponse.toApiException(json: Json): ApiException {
    val rawBody = runCatching { bodyAsText() }.getOrNull()
    val detail = rawBody
        ?.takeIf { it.isNotBlank() }
        ?.let { body ->
            runCatching {
                json.decodeFromString<ErrorResponse>(body).detail
            }.getOrNull()
        }
        ?.takeIf { it.isNotBlank() }

    val fallbackMessage = "Request failed with HTTP ${status.value}"
    return ApiException(
        statusCode = status.value,
        message = detail ?: fallbackMessage,
        rawBody = rawBody,
    )
}
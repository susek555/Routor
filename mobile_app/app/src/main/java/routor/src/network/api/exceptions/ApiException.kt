package routor.src.network.api.exceptions

class ApiException(
    val statusCode: Int,
    override val message: String,
    val rawBody: String? = null,
) : RuntimeException(message)
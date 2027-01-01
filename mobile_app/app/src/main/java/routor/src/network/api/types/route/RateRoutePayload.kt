package routor.src.network.api.types.route

import kotlinx.serialization.Serializable

@Serializable
data class RateRoutePayload(
    val rating: Int
)
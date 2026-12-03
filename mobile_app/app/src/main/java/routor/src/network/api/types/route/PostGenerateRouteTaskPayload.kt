package routor.src.network.api.types.route

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import org.maplibre.android.geometry.LatLng

@Serializable
data class PostGenerateRouteTaskPayload(
    @SerialName("fcm_token")
    val fcmToken: String,

    val center: GeoPoint,

    @SerialName("target_distance")
    val targetDistance: Float
) {
    constructor(
        fcmToken: String,
        center: LatLng,
        targetDistance: Float
    ) : this(
        fcmToken = fcmToken,
        center = GeoPoint(
            longitude = center.longitude,
            latitude = center.latitude
        ),
        targetDistance = targetDistance
    )

    @Serializable
    data class GeoPoint(
        val longitude: Double,
        val latitude: Double
    )
}
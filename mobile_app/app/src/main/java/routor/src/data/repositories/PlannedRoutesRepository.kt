package routor.src.data.repositories

import routor.src.data.database.PlannedRoutesDao
import routor.src.data.types.PlannedRoute
import routor.src.network.api.RouteApi
import routor.src.network.api.types.route.RateRoutePayload
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class PlannedRoutesRepository @Inject constructor(
    private val plannedRoutesDao: PlannedRoutesDao,
    private val routeApi: RouteApi
) {
    suspend fun insertRoute(route: PlannedRoute): Long {
        return plannedRoutesDao.insertRoute(route)
    }

    fun getRoute(id: Long): PlannedRoute? {
        return plannedRoutesDao.getRoute(id)
    }

    suspend fun pickRoute(routeId: String): String {
        return routeApi.pickRoute(routeId)
    }

    suspend fun rateRoute(ratingId: String, rating: Int) {
        val cleanId = ratingId
            .trim()
            .removePrefix("%22")
            .removeSuffix("%22")
            .removeSurrounding("\"")
            .removeSurrounding("'")
            .trim()
        // idk why but it has to be this way

        routeApi.rateRoute(cleanId, RateRoutePayload(rating))
    }

    suspend fun editRouteRating(id: Long, rating: Int): PlannedRoute? {
        val plannedRoute = plannedRoutesDao.getRoute(id) ?: return null

        val ratingId = plannedRoute.ratingUUID
        if (!ratingId.isNullOrBlank()) {
            rateRoute(ratingId, rating)
        }

        val updatedRoute = plannedRoute.copy(rating = rating)
        val rowsUpdated = plannedRoutesDao.updateRoute(updatedRoute)

        return if (rowsUpdated > 0) updatedRoute else null
    }
}
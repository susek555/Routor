package routor.src.screens.routeDetails

sealed interface RouteDetailsEvent {
    data object ShowEditRouteNameDialog: RouteDetailsEvent
    data object ShowEditRouteRatingDialog: RouteDetailsEvent
    data object ShowDeleteRouteDialog: RouteDetailsEvent
    data object HideRouteDialog: RouteDetailsEvent
    data object DeleteRoute: RouteDetailsEvent
    data class EditRouteName(val name: String): RouteDetailsEvent
    data class EditRouteRating(val rating: Int): RouteDetailsEvent
    data object FollowRouteAgain : RouteDetailsEvent
}
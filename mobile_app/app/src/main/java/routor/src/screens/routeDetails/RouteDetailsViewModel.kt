package routor.src.screens.routeDetails

import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import androidx.navigation.toRoute
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.maplibre.android.geometry.LatLng
import routor.src.data.repositories.PlannedRoutesRepository
import routor.src.data.repositories.PointRepository
import routor.src.data.repositories.RouteRepository
import routor.src.data.types.Route
import routor.src.dialogFactory.confirmDialog.ConfirmDialogConfig
import routor.src.dialogFactory.confirmDialog.ConfirmDialogConfigState
import routor.src.dialogFactory.confirmDialog.ConfirmDialogFactory
import routor.src.dialogFactory.confirmDialog.ConfirmDialogState
import routor.src.navigation.screens.RouteDetailsNavRoute
import routor.src.state.ActiveRideHolder
import routor.src.state.types.FollowedRoute
import javax.inject.Inject

@HiltViewModel
class RouteDetailsViewModel @Inject constructor(
    savedStateHandle: SavedStateHandle,
    private val routesRepository: RouteRepository,
    private val pointsRepository: PointRepository,
    private val plannedRoutesRepository: PlannedRoutesRepository,
    private val activeRideHolder: ActiveRideHolder,
    private val dialogFactory: ConfirmDialogFactory

) : ViewModel() {
    private val routeId = savedStateHandle.toRoute<RouteDetailsNavRoute>().routeId

    // Refresh trigger for plannedRoute after rating update
    private val _ratingRevision = MutableStateFlow(0)

    // Download followed route
    @OptIn(ExperimentalCoroutinesApi::class)
    private val routeWithPlannedFlow = combine(
        routesRepository.getRoute(routeId),
        _ratingRevision
    ) { route, _ -> route }
        .flatMapLatest { route ->
            if (route == null) {
                flowOf(null to null)
            } else {
                flow {
                    val planned = route.plannedRouteId?.let { plannedId ->
                        plannedRoutesRepository.getRoute(plannedId)
                    }
                    emit(route to planned)
                }.flowOn(Dispatchers.IO)
            }
        }

    // Init UI State
    val uiState: StateFlow<RouteDetailsUiState> = combine(
        routeWithPlannedFlow,
        flow {
            emit(pointsRepository.getPointsForRoute(routeId))
        }.flowOn(Dispatchers.IO)
    ) { (route, plannedRoute), points ->
        if (route == null) {
            RouteDetailsUiState.Error
        } else {
            RouteDetailsUiState.Success(
                route = route,
                points = points,
                plannedRoute = plannedRoute
            )
        }
    }.stateIn(
        scope = viewModelScope,
        started = SharingStarted.WhileSubscribed(5000),
        initialValue = RouteDetailsUiState.Loading
    )

    private val currentSuccessState: RouteDetailsUiState.Success?
        get() = uiState.value as? RouteDetailsUiState.Success

    // Route access
    private val currentRoute: Route?
        get() = (uiState.value as? RouteDetailsUiState.Success)?.route

    // Dialogs state
    private val _isRouteDialogOpen = MutableStateFlow(false)
    private val _routeDialogConfig = MutableStateFlow<ConfirmDialogConfig?>(
        dialogFactory.create(
            ConfirmDialogConfigState.None,
            onConfirm = {},
            onDismiss = {}
        )
    )
    val routeDialogState = combine(_isRouteDialogOpen, _routeDialogConfig) { isVisible, config ->
        ConfirmDialogState(isVisible, config)
    }.stateIn(viewModelScope, SharingStarted.WhileSubscribed(5000), ConfirmDialogState(false, null))

    // Navigate back on route deletion event
    private val _routeDeletedEvent = Channel<Boolean>()
    val routeDeletedEvent = _routeDeletedEvent.receiveAsFlow()

    private val _navigateToMainEvent = Channel<Unit>()
    val navigateToMainEvent = _navigateToMainEvent.receiveAsFlow()

    fun onEvent(event: RouteDetailsEvent) {
        when (event) {
            RouteDetailsEvent.HideRouteDialog -> {
                _isRouteDialogOpen.value = false
            }

            is RouteDetailsEvent.ShowEditRouteNameDialog -> {
                val route = currentRoute ?: return
                setDialogConfig(DialogConfig.EDIT_NAME, route)
                _isRouteDialogOpen.value = true
            }

            RouteDetailsEvent.ShowEditRouteRatingDialog -> {
                val route = currentRoute ?: return
                setDialogConfig(DialogConfig.EDIT_RATING, route)
                _isRouteDialogOpen.value = true
            }

            is RouteDetailsEvent.ShowDeleteRouteDialog -> {
                val route = currentRoute ?: return
                setDialogConfig(DialogConfig.DELETE, route)
                _isRouteDialogOpen.value = true
            }

            is RouteDetailsEvent.DeleteRoute -> {
                val route = currentRoute ?: return
                viewModelScope.launch {
                    routesRepository.deleteRoute(route)
                    _routeDeletedEvent.send(true)
                }
                _isRouteDialogOpen.value = false
            }

            is RouteDetailsEvent.EditRouteName -> {
                val route = currentRoute ?: return
                viewModelScope.launch {
                    routesRepository.updateRoute(route.copy(name = event.name))
                }
                _isRouteDialogOpen.value = false
            }

            is RouteDetailsEvent.EditRouteRating -> {
                val planned = currentSuccessState?.plannedRoute ?: return
                viewModelScope.launch {
                    val result = runCatching {
                        withContext(Dispatchers.IO) {
                            plannedRoutesRepository.editRouteRating(planned.id, event.rating)
                        }
                    }
                    result
                        .onSuccess {
                            _ratingRevision.value++
                        }
                        .onFailure { error ->
                            if (error is CancellationException) throw error
                            println("Failed to update rating for plannedRouteId=${planned.id}: $error")
                        }
                    _isRouteDialogOpen.value = false
                }
            }

            RouteDetailsEvent.FollowRouteAgain -> {
                val state = currentSuccessState ?: return
                val planned = state.plannedRoute

                val routeToFollow = if (planned != null) {
                    FollowedRoute(
                        distanceMeters = planned.targetDistanceMeters,
                        points = planned.points,
                        ratingUUID = planned.ratingUUID,
                        rating = planned.rating
                    )
                } else {
                    // If no route was followed, take recorded path as followed route
                    FollowedRoute(
                        distanceMeters = state.route.distanceKm * 1000.0,
                        points = state.points.map { LatLng(it.latitude, it.longitude) }
                    )
                }

                activeRideHolder.setFollowedRoute(routeToFollow)
                viewModelScope.launch {
                    _navigateToMainEvent.send(Unit)
                }
            }
        }
    }

    private enum class DialogConfig {
        EDIT_NAME, EDIT_RATING, DELETE,
    }

    private fun setDialogConfig(config: DialogConfig, route: Route) {
        if(config == DialogConfig.EDIT_NAME){
            _routeDialogConfig.value = dialogFactory.create(
                ConfirmDialogConfigState.EditRouteName,
                onConfirm = { result ->
                    result.text?.let { name ->
                        onEvent(RouteDetailsEvent.EditRouteName(name))
                    }
                },
                onDismiss = { onEvent(RouteDetailsEvent.HideRouteDialog)},
                baseTextState = route.name
            )
        }
        else if (config == DialogConfig.EDIT_RATING) {
            _routeDialogConfig.value = dialogFactory.create(
                ConfirmDialogConfigState.EditRouteRating,
                onConfirm = { result ->
                    result.rating?.let { rating ->
                        onEvent(RouteDetailsEvent.EditRouteRating(rating))
                    }
                },
                onDismiss = { onEvent(RouteDetailsEvent.HideRouteDialog) },
                baseRating = currentSuccessState?.plannedRoute?.rating
            )
        }
        else if(config == DialogConfig.DELETE) {
            _routeDialogConfig.value = dialogFactory.create(
                ConfirmDialogConfigState.DeleteRoute,
                onConfirm = { onEvent(RouteDetailsEvent.DeleteRoute)},
                onDismiss = { onEvent(RouteDetailsEvent.HideRouteDialog)},
                routeName = route.name
            )
        }
    }
}
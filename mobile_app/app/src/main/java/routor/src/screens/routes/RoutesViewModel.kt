package routor.src.screens.routes

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.catch
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import routor.src.data.repositories.RouteRepository
import routor.src.data.types.Route
import javax.inject.Inject

@HiltViewModel
class RoutesViewModel @Inject constructor(
    routesRepository: RouteRepository
) : ViewModel() {

    val uiState: StateFlow<RoutesUiState> = routesRepository
        .getAllRoutes()
        .map<List<Route>, RoutesUiState> { routes -> RoutesUiState.Success(routes) }
        .catch { e -> emit(RoutesUiState.Error(e.message)) }
        .stateIn(
            scope = viewModelScope,
            started = SharingStarted.WhileSubscribed(5_000),
            initialValue = RoutesUiState.Loading
        )
}
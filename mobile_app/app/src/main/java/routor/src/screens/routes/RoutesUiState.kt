package routor.src.screens.routes

import routor.src.data.types.Route

sealed interface RoutesUiState {
    data object Loading : RoutesUiState
    data class Success(val routes: List<Route>) : RoutesUiState
    data class Error(val message: String?) : RoutesUiState
}
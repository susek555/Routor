package routor.src.screens.generations

import org.maplibre.android.geometry.LatLng

sealed interface GenerationsEvent {
    data class DistanceChanged(val distanceKm: Float) : GenerationsEvent
    data class CenterPointChanged(val center: LatLng) : GenerationsEvent
    data object StartGeneration : GenerationsEvent
    data object SelectNextVariant : GenerationsEvent
    data object SelectPreviousVariant : GenerationsEvent
    data object ConfirmVariant : GenerationsEvent
    data object ResetToForm : GenerationsEvent
    data object UseCurrentLocation : GenerationsEvent
}

sealed interface GenerationsEffect {
    data object NavigateToMain : GenerationsEffect
}
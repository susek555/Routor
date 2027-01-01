package routor.src.screens.generations

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.catch
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.maplibre.android.geometry.LatLng
import routor.src.data.repositories.GenerationsRepository
import routor.src.data.repositories.LocationRepository
import routor.src.data.repositories.PlannedRoutesRepository
import routor.src.network.api.types.route.FailedRouteGenerationTaskStatus
import routor.src.network.api.types.route.ProgressRouteGenerationTaskStatus
import routor.src.network.api.types.route.RouteGenerationTaskStatus
import routor.src.network.api.types.route.RouteGenerationTaskStatusEnum
import routor.src.state.ActiveRideHolder
import routor.src.state.GenerationsInfoHolder
import routor.src.state.types.FollowedRoute
import javax.inject.Inject

@HiltViewModel
class GenerationsViewModel @Inject constructor(
    private val generationsRepository: GenerationsRepository,
    private val locationRepository: LocationRepository,
    private val plannedRoutesRepository: PlannedRoutesRepository,
    private val activeRideHolder: ActiveRideHolder,
    private val generationsInfoHolder: GenerationsInfoHolder,
) : ViewModel() {

    private val _uiState = MutableStateFlow(GenerationsScreenUiState())
    val uiState = _uiState.asStateFlow()

    private val _effects = Channel<GenerationsEffect>(Channel.BUFFERED)
    val effects = _effects.receiveAsFlow()

    private var generationJob: Job? = null
    private var activeTaskId: String? = null
    private var isStartingTask: Boolean = false

    init {
        viewModelScope.launch {
            locationRepository.currentLocation.collect { loc ->
                if (loc != null) {
                    _uiState.update { state ->
                        state.copy(
                            currentLocation = loc,
                            centerPoint = state.centerPoint ?: loc
                        )
                    }
                }
            }
        }

        viewModelScope.launch {
            generationsInfoHolder.taskId
                .map { it?.takeIf { id -> id.isNotBlank() } }
                .distinctUntilChanged()
                .collect { savedTaskId ->
                    if (savedTaskId != null && !isStartingTask && savedTaskId != activeTaskId) {
                        resumeTaskGeneration(savedTaskId)
                    }
                }
        }
    }

    fun onEvent(event: GenerationsEvent) {
        when (event) {
            is GenerationsEvent.DistanceChanged -> onDistanceChanged(event.distanceKm)
            is GenerationsEvent.CenterPointChanged -> onCenterPointChanged(event.center)
            is GenerationsEvent.StartGeneration -> startGeneration()
            is GenerationsEvent.SelectNextVariant -> selectNextVariant()
            is GenerationsEvent.SelectPreviousVariant -> selectPreviousVariant()
            is GenerationsEvent.ConfirmVariant -> confirmSelectedVariant()
            is GenerationsEvent.ResetToForm -> resetToForm()
            is GenerationsEvent.UseCurrentLocation -> useCurrentLocation()
        }
    }

    private fun onDistanceChanged(newDistanceKm: Float) {
        _uiState.update { it.copy(targetDistanceKm = newDistanceKm) }
    }

    private fun onCenterPointChanged(newCenter: LatLng) {
        _uiState.update { it.copy(centerPoint = newCenter) }
    }

    private fun useCurrentLocation() {
        val gpsPoint = _uiState.value.currentLocation ?: return
        _uiState.update { it.copy(centerPoint = gpsPoint) }
    }

    private fun startGeneration() {
        val center = _uiState.value.centerPoint
            ?: return _uiState.setError("Failed to set start point.")

        val distanceKm = _uiState.value.targetDistanceKm.takeIf { it > 0f }
            ?: return _uiState.setError("Incorrect distance value.")

        val distanceMeters = distanceKm * 1000f

        generationJob?.cancel()
        isStartingTask = true
        generationJob = viewModelScope.launch {
            _uiState.update {
                it.copy(phase = GenerationsPhase.Generating(steps = initialGenerationSteps()))
            }

            try {
                val taskId = generationsRepository.startRouteGeneration(
                    center = center,
                    targetDistanceMeters = distanceMeters,
                )
                activeTaskId = taskId
                generationsInfoHolder.setTaskId(taskId)
                isStartingTask = false

                observeTaskPipeline(taskId)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                clearSavedTaskId()
                _uiState.setError(e.localizedMessage ?: "Unknown error")
            } finally {
                isStartingTask = false
            }
        }
    }

    private fun resumeTaskGeneration(taskId: String) {
        activeTaskId = taskId
        generationJob?.cancel()
        generationJob = viewModelScope.launch {
            _uiState.update {
                it.copy(phase = GenerationsPhase.Generating(steps = initialGenerationSteps()))
            }

            try {
                observeTaskPipeline(taskId)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                clearSavedTaskId()
                _uiState.setError(e.localizedMessage ?: "Failed to resume route generation")
            }
        }
    }

    private suspend fun observeTaskPipeline(taskId: String) {
        var lastActiveOrder = GenerationStage.LOADING_GRAPH.order

        generationsRepository.observeTaskProgress(taskId)
            .catch { e ->
                val currentSteps = (_uiState.value.phase as? GenerationsPhase.Generating)?.steps.orEmpty()
                _uiState.setError(
                    message = e.localizedMessage ?: "WebSocket connection failed",
                    steps = currentSteps,
                )
            }
            .collect { wsStatus ->
                mapStateToOrder(wsStatus.state)?.let { lastActiveOrder = it }
                val updatedSteps = buildStepsFromWsStatus(wsStatus, lastActiveOrder)

                when (wsStatus.state) {
                    RouteGenerationTaskStatusEnum.LOADING_GRAPH,
                    RouteGenerationTaskStatusEnum.SIMPLIFYING_GRAPH,
                    RouteGenerationTaskStatusEnum.GENERATING_ROUTE,
                    RouteGenerationTaskStatusEnum.INCLUDING_PREFERENCES -> {
                        _uiState.update {
                            it.copy(phase = GenerationsPhase.Generating(updatedSteps))
                        }
                    }

                    RouteGenerationTaskStatusEnum.FAILED -> {
                        clearSavedTaskId()
                        val errorMsg = (wsStatus.payload as? FailedRouteGenerationTaskStatus)?.errorMessage
                            ?: "Failed to generate route - unknown error"
                        _uiState.setError(errorMsg, updatedSteps)
                    }

                    RouteGenerationTaskStatusEnum.COMPLETED -> {
                        _uiState.update {
                            it.copy(phase = GenerationsPhase.Generating(updatedSteps))
                        }

                        val variants = generationsRepository.getRouteVariants(taskId)
                        clearSavedTaskId()
                        if (variants.isEmpty()) {
                            _uiState.setError("No route variants were returned.", updatedSteps)
                        } else {
                            _uiState.update {
                                it.copy(
                                    phase = GenerationsPhase.SelectingVariant(
                                        variants = variants,
                                        currentIndex = 0,
                                        personalModelUsed = variants.first().personalModelUsed
                                    ),
                                )
                            }
                        }
                    }
                }
            }
    }

    private fun clearSavedTaskId() {
        activeTaskId = null
        generationsInfoHolder.clearTaskId()
    }

    private fun selectNextVariant() {
        _uiState.update { state ->
            val currentPhase = state.phase as? GenerationsPhase.SelectingVariant ?: return@update state
            if (!currentPhase.hasNext) return@update state
            state.copy(phase = currentPhase.copy(currentIndex = currentPhase.currentIndex + 1))
        }
    }

    private fun selectPreviousVariant() {
        _uiState.update { state ->
            val currentPhase = state.phase as? GenerationsPhase.SelectingVariant ?: return@update state
            if (!currentPhase.hasPrevious) return@update state
            state.copy(phase = currentPhase.copy(currentIndex = currentPhase.currentIndex - 1))
        }
    }

    private fun confirmSelectedVariant() {
        val currentPhase = _uiState.value.phase as? GenerationsPhase.SelectingVariant ?: return
        val chosen = currentPhase.currentVariant ?: return

        viewModelScope.launch {
            try {
                val ratingUUID = plannedRoutesRepository.pickRoute(chosen.id)
                clearSavedTaskId()

                activeRideHolder.setFollowedRoute(
                    FollowedRoute(
                        distanceMeters = chosen.distanceMeters,
                        points = chosen.points,
                        ratingUUID = ratingUUID
                    ),
                )

                _effects.send(GenerationsEffect.NavigateToMain)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _uiState.setError(e.localizedMessage ?: "Failed to confirm route")
            }
        }
    }

    private fun resetToForm() {
        generationJob?.cancel()
        isStartingTask = false
        clearSavedTaskId()
        _uiState.update { it.copy(phase = GenerationsPhase.Configuring) }
    }

    private fun MutableStateFlow<GenerationsScreenUiState>.setError(
        message: String,
        steps: List<GenerationStepItem> = emptyList(),
    ) {
        update {
            it.copy(phase = GenerationsPhase.Error(message = message, steps = steps))
        }
    }

    private fun mapStateToOrder(state: RouteGenerationTaskStatusEnum): Int? = when (state) {
        RouteGenerationTaskStatusEnum.LOADING_GRAPH -> GenerationStage.LOADING_GRAPH.order
        RouteGenerationTaskStatusEnum.SIMPLIFYING_GRAPH -> GenerationStage.SIMPLIFYING_GRAPH.order
        RouteGenerationTaskStatusEnum.GENERATING_ROUTE -> GenerationStage.GENERATING_ROUTE.order
        RouteGenerationTaskStatusEnum.INCLUDING_PREFERENCES -> GenerationStage.INCLUDING_PREFERENCES.order
        RouteGenerationTaskStatusEnum.COMPLETED -> GenerationStage.entries.size + 1
        RouteGenerationTaskStatusEnum.FAILED -> null
    }

    private fun initialGenerationSteps(): List<GenerationStepItem> =
        buildSteps(
            currentOrder = GenerationStage.LOADING_GRAPH.order,
            isCompleted = false,
            isFailed = false,
            generatingSubtitle = null,
        )

    private fun buildStepsFromWsStatus(
        status: RouteGenerationTaskStatus,
        fallbackOrder: Int,
    ): List<GenerationStepItem> {
        val progressPayload = status.payload as? ProgressRouteGenerationTaskStatus
        val currentOrder = mapStateToOrder(status.state) ?: fallbackOrder

        val generatingSubtitle = when {
            progressPayload != null -> "Variant ${progressPayload.done} of ${progressPayload.total}"
            status.state == RouteGenerationTaskStatusEnum.COMPLETED -> "All variants ready"
            else -> null
        }

        return buildSteps(
            currentOrder = currentOrder,
            isCompleted = status.state == RouteGenerationTaskStatusEnum.COMPLETED,
            isFailed = status.state == RouteGenerationTaskStatusEnum.FAILED,
            generatingSubtitle = generatingSubtitle,
        )
    }

    private fun buildSteps(
        currentOrder: Int,
        isCompleted: Boolean,
        isFailed: Boolean,
        generatingSubtitle: String?,
    ): List<GenerationStepItem> =
        GenerationStage.entries.map { stage ->
            val stepStatus = when {
                isCompleted -> StepStatus.COMPLETED
                isFailed && stage.order == currentOrder -> StepStatus.FAILED
                stage.order < currentOrder -> StepStatus.COMPLETED
                stage.order == currentOrder -> StepStatus.IN_PROGRESS
                else -> StepStatus.PENDING
            }

            GenerationStepItem(
                id = stage.id,
                title = stage.title,
                subtitle = if (stage == GenerationStage.GENERATING_ROUTE) generatingSubtitle else null,
                status = stepStatus,
            )
        }
}
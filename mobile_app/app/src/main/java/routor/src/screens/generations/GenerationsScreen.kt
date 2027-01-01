package routor.src.screens.generations

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.hilt.navigation.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import routor.src.data.token.SessionState
import routor.src.screens.generations.views.AuthPromptView
import routor.src.screens.generations.views.GenerationsConfiguringView
import routor.src.screens.generations.views.GenerationsErrorView
import routor.src.screens.generations.views.GenerationsProgressView
import routor.src.screens.generations.views.GenerationsVariantSelectionView

@Composable
fun GenerationsScreen(
    onNavigateToMain: () -> Unit,
    viewModel: GenerationsViewModel = hiltViewModel(),
    authViewModel: AuthViewModel = hiltViewModel(),
) {
    val uiState by viewModel.uiState.collectAsStateWithLifecycle()
    val sessionState by authViewModel.sessionState.collectAsStateWithLifecycle()
    val authUiState by authViewModel.uiState.collectAsStateWithLifecycle()

    LaunchedEffect(viewModel) {
        viewModel.effects.collect { effect ->
            when (effect) {
                GenerationsEffect.NavigateToMain -> onNavigateToMain()
            }
        }
    }

    LaunchedEffect(sessionState) {
        if (sessionState is SessionState.Unauthenticated) {
            viewModel.onEvent(GenerationsEvent.ResetToForm)
        }
    }

    Surface(modifier = Modifier.fillMaxSize()) {
        when (sessionState) {
            is SessionState.Loading -> {
                Box(
                    modifier = Modifier.fillMaxSize(),
                    contentAlignment = Alignment.Center,
                ) {
                    CircularProgressIndicator()
                }
            }

            is SessionState.Unauthenticated -> {
                AuthPromptView(
                    uiState = authUiState,
                    onEvent = authViewModel::onEvent,
                )
            }

            is SessionState.Authenticated -> {
                when (val phase = uiState.phase) {
                    is GenerationsPhase.Configuring -> {
                        GenerationsConfiguringView(
                            currentLocation = uiState.currentLocation,
                            centerPoint = uiState.centerPoint,
                            targetDistanceKm = uiState.targetDistanceKm,
                            onDistanceChanged = { viewModel.onEvent(GenerationsEvent.DistanceChanged(it)) },
                            onCenterPointChanged = { viewModel.onEvent(GenerationsEvent.CenterPointChanged(it)) },
                            onUseCurrentLocation = { viewModel.onEvent(GenerationsEvent.UseCurrentLocation) },
                            onStartGeneration = { viewModel.onEvent(GenerationsEvent.StartGeneration) },
                            onLogout = { authViewModel.onEvent(AuthEvent.Logout) },
                        )
                    }

                    is GenerationsPhase.Generating -> {
                        GenerationsProgressView(
                            steps = phase.steps,
                            onCancel = { viewModel.onEvent(GenerationsEvent.ResetToForm) },
                        )
                    }

                    is GenerationsPhase.SelectingVariant -> {
                        GenerationsVariantSelectionView(
                            phase = phase,
                            onPreviousVariant = { viewModel.onEvent(GenerationsEvent.SelectPreviousVariant) },
                            onNextVariant = { viewModel.onEvent(GenerationsEvent.SelectNextVariant) },
                            onConfirmVariant = { viewModel.onEvent(GenerationsEvent.ConfirmVariant) },
                            onRegenerate = { viewModel.onEvent(GenerationsEvent.ResetToForm) },
                        )
                    }

                    is GenerationsPhase.Error -> {
                        GenerationsErrorView(
                            message = phase.message,
                            steps = phase.steps,
                            onRetry = { viewModel.onEvent(GenerationsEvent.ResetToForm) },
                        )
                    }
                }
            }
        }
    }
}
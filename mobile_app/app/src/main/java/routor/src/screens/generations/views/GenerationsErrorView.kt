package routor.src.screens.generations.views

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.dp
import routor.src.screens.generations.GenerationStepItem

@Composable
fun GenerationsErrorView(
    message: String,
    steps: List<GenerationStepItem>,
    onRetry: () -> Unit,
) {
    ErrorView(
        title = "Generation Failed",
        message = message,
        actionLabel = "Back to Configuration",
        onAction = onRetry,
        extraContent = if (steps.isNotEmpty()) {
            {
                Column(verticalArrangement = Arrangement.spacedBy(16.dp)) {
                    steps.forEach { step ->
                        GenerationStepRow(step = step)
                    }
                }
            }
        } else {
            null
        },
    )
}
package routor.src.dialogFactory.confirmDialog

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Star
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TextField
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp

@Composable
fun ConfirmDialog(
    config: ConfirmDialogConfig
) {
    var inputText by remember { mutableStateOf(config.baseTextState) }
    var selectedRating by remember { mutableStateOf(config.baseRating) }

    LaunchedEffect(config) {
        inputText = config.baseTextState
        selectedRating = config.baseRating
    }

    val isTextValid = !config.hasTextField || !config.isTextRequired || inputText.isNotBlank()
    val isRatingValid = !config.hasRating || !config.isRatingRequired || (selectedRating in 1..5)
    val canConfirm = isTextValid && isRatingValid

    AlertDialog(
        onDismissRequest = config.onDismiss,
        title = {
            Text(text = config.mainText)
        },
        text = {
            if (config.hasRating || config.hasTextField) {
                Column(
                    modifier = Modifier.fillMaxWidth(),
                    verticalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    if (config.hasTextField) {
                        TextField(
                            value = inputText,
                            onValueChange = { inputText = it },
                            placeholder = { Text(config.textFieldShadowText) },
                            modifier = Modifier.fillMaxWidth()
                        )
                    }
                    if (config.hasRating) {
                        RatingBar(
                            rating = selectedRating,
                            onRatingSelected = { selectedRating = it }
                        )
                    }
                }
            }
        },
        confirmButton = {
            TextButton(
                onClick = {
                    config.onConfirm(
                        ConfirmDialogResult(
                            text = if (config.hasTextField) inputText else null,
                            rating = if (config.hasRating) selectedRating else null
                        )
                    )
                },
                enabled = canConfirm
            ) {
                Text("Confirm")
            }
        },
        dismissButton = {
            TextButton(
                onClick = config.onDismiss
            ) {
                Text("Cancel")
            }
        }
    )
}

@Composable
private fun RatingBar(
    rating: Int?,
    onRatingSelected: (Int) -> Unit,
    modifier: Modifier = Modifier
) {
    Column(
        modifier = modifier.fillMaxWidth(),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(4.dp)
    ) {
        Text(
            text = if (rating != null) "Rating ($rating/5)" else "Rating",
            style = MaterialTheme.typography.labelMedium,
            fontWeight = FontWeight.SemiBold,
            color = MaterialTheme.colorScheme.onSurfaceVariant
        )
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.Center,
            verticalAlignment = Alignment.CenterVertically
        ) {
            for (star in 1..5) {
                val isSelected = rating != null && star <= rating
                IconButton(onClick = { onRatingSelected(star) }) {
                    Icon(
                        imageVector = Icons.Filled.Star,
                        contentDescription = "Rating $star of 5",
                        tint = if (isSelected) {
                            MaterialTheme.colorScheme.primary
                        } else {
                            MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.25f)
                        }
                    )
                }
            }
        }
    }
}
package routor.src.dialogFactory.confirmDialog

data class ConfirmDialogResult(
    val text: String? = null,
    val rating: Int? = null
)

data class ConfirmDialogConfig(
    val mainText: String,
    val hasTextField: Boolean = false,
    val textFieldShadowText: String = "",
    val baseTextState: String = "",
    val isTextRequired: Boolean = false,
    val hasRating: Boolean = false,
    val baseRating: Int? = null,
    val isRatingRequired: Boolean = false,
    val onConfirm: (ConfirmDialogResult) -> Unit,
    val onDismiss: () -> Unit
)
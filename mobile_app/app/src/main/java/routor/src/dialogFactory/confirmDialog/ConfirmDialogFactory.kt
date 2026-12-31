package routor.src.dialogFactory.confirmDialog

import javax.inject.Inject
import javax.inject.Singleton

@Singleton
class ConfirmDialogFactory @Inject constructor() {
    fun create(
        state: ConfirmDialogConfigState,
        onConfirm: (ConfirmDialogResult) -> Unit,
        onDismiss: () -> Unit,
        routeName: String? = "[ unknown ]",
        baseTextState: String? = "",
        baseRating: Int? = null
    ): ConfirmDialogConfig? {
        return when (state) {
            ConfirmDialogConfigState.RouteAskForName -> ConfirmDialogConfig(
                mainText = "Enter name and rating for this route",
                hasTextField = true,
                textFieldShadowText = "Name...",
                isTextRequired = true,
                hasRating = true,
                baseRating = null,
                isRatingRequired = true,
                onConfirm = onConfirm,
                onDismiss = onDismiss
            )

            ConfirmDialogConfigState.RouteNotLongEnough -> ConfirmDialogConfig(
                mainText = "Route is not long enough",
                onConfirm = onConfirm,
                onDismiss = onDismiss
            )

            ConfirmDialogConfigState.EditRouteName -> ConfirmDialogConfig(
                mainText = "Change name of this route",
                hasTextField = true,
                textFieldShadowText = "Name...",
                baseTextState = baseTextState.orEmpty(),
                isTextRequired = true,
                onConfirm = onConfirm,
                onDismiss = onDismiss
            )

            ConfirmDialogConfigState.DeleteRoute -> ConfirmDialogConfig(
                mainText = "Are you sure you want to delete route named $routeName",
                onConfirm = onConfirm,
                onDismiss = onDismiss
            )

            ConfirmDialogConfigState.EditRouteRating -> ConfirmDialogConfig(
                mainText = "Edit rating for this route",
                hasRating = true,
                baseRating = baseRating,
                isRatingRequired = true,
                onConfirm = onConfirm,
                onDismiss = onDismiss
            )

            ConfirmDialogConfigState.None -> null
        }
    }
}
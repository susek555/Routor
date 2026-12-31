package routor.src.dialogFactory.confirmDialog

sealed class ConfirmDialogConfigState {
    data object None: ConfirmDialogConfigState()
    data object RouteNotLongEnough: ConfirmDialogConfigState()
    data object RouteAskForName: ConfirmDialogConfigState()
    data object EditRouteName: ConfirmDialogConfigState()
    data object EditRouteRating: ConfirmDialogConfigState()
    data object DeleteRoute: ConfirmDialogConfigState()
}
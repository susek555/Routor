package routor.src.screens.generations.views

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.LocationOn
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.Button
import androidx.compose.material3.FilledTonalIconButton
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedCard
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import org.maplibre.android.geometry.LatLng
import routor.src.utils.MapHelper
import java.util.Locale

@Composable
fun GenerationsConfiguringView(
    currentLocation: LatLng?,
    centerPoint: LatLng?,
    targetDistanceKm: Float,
    onDistanceChanged: (Float) -> Unit,
    onCenterPointChanged: (LatLng) -> Unit,
    onUseCurrentLocation: () -> Unit,
    onStartGeneration: () -> Unit,
    onLogout: () -> Unit,
) {
    val context = LocalContext.current
    val currentOnCenterPointChanged = rememberUpdatedState(onCenterPointChanged)

    val mapView = remember {
        MapHelper.getPickerMapView(context) { pickedPoint ->
            currentOnCenterPointChanged.value(pickedPoint)
        }
    }
    MapHelper.SetupMapLifecycleEvents(mapView)

    LaunchedEffect(centerPoint != null) {
        centerPoint?.let {
            MapHelper.displayStartPoint(mapView, it, moveCamera = true)
        }
    }

    LaunchedEffect(centerPoint) {
        centerPoint?.let {
            MapHelper.displayStartPoint(mapView, it, moveCamera = false)
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(24.dp),
        verticalArrangement = Arrangement.SpaceBetween,
    ) {
        Column(verticalArrangement = Arrangement.spacedBy(20.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = "Generate a Route",
                    style = MaterialTheme.typography.headlineMedium,
                    fontWeight = FontWeight.Bold,
                )

                TextButton(onClick = onLogout) {
                    Icon(
                        imageVector = Icons.AutoMirrored.Filled.ArrowBack,
                        contentDescription = "Sign out",
                        modifier = Modifier.size(18.dp),
                    )
                    Spacer(modifier = Modifier.width(6.dp))
                    Text("Log out")
                }
            }

            OutlinedCard(modifier = Modifier.fillMaxWidth()) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            Icon(
                                imageVector = Icons.Default.LocationOn,
                                contentDescription = null,
                                tint = MaterialTheme.colorScheme.primary,
                            )
                            Text(
                                text = "Starting Point",
                                style = MaterialTheme.typography.titleMedium,
                                fontWeight = FontWeight.SemiBold,
                            )
                        }

                        TextButton(
                            onClick = {
                                currentLocation?.let { loc ->
                                    onUseCurrentLocation()
                                    MapHelper.displayStartPoint(mapView, loc, moveCamera = true)
                                }
                            },
                            enabled = currentLocation != null,
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 0.dp),
                        ) {
                            Icon(
                                imageVector = Icons.Default.LocationOn,
                                contentDescription = null,
                                modifier = Modifier.size(16.dp),
                            )
                            Spacer(modifier = Modifier.width(4.dp))
                            Text("GPS")
                        }
                    }

                    Text(
                        text = if (centerPoint != null) {
                            String.format(
                                Locale.US,
                                "Lat: %.5f, Lon: %.5f (tap map to change)",
                                centerPoint.latitude,
                                centerPoint.longitude,
                            )
                        } else {
                            "Tap on the map to pick a start point or wait for GPS."
                        },
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )

                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(220.dp)
                            .clip(RoundedCornerShape(12.dp))
                    ) {
                        AndroidView(
                            factory = { mapView },
                            modifier = Modifier.fillMaxSize()
                        )

                        if (centerPoint != null) {
                            FilledTonalIconButton(
                                onClick = {
                                    MapHelper.displayStartPoint(mapView, centerPoint, moveCamera = true)
                                },
                                modifier = Modifier
                                    .align(Alignment.BottomEnd)
                                    .padding(8.dp)
                            ) {
                                Icon(
                                    imageVector = Icons.Default.LocationOn,
                                    contentDescription = "Center on start point"
                                )
                            }
                        }
                    }
                }
            }

            OutlinedCard(modifier = Modifier.fillMaxWidth()) {
                Column(
                    modifier = Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.Bottom,
                    ) {
                        Text(
                            text = "Target Distance",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Text(
                            text = String.format(Locale.US, "%.1f km", targetDistanceKm),
                            style = MaterialTheme.typography.headlineSmall,
                            color = MaterialTheme.colorScheme.primary,
                            fontWeight = FontWeight.Bold,
                        )
                    }

                    Slider(
                        value = targetDistanceKm,
                        onValueChange = { raw ->
                            val stepped = (raw * 2).toInt() / 2f
                            onDistanceChanged(stepped.coerceAtLeast(1.0f))
                        },
                        valueRange = 1f..30f,
                    )

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Text("1 km", style = MaterialTheme.typography.labelSmall)
                        Text("15 km", style = MaterialTheme.typography.labelSmall)
                        Text("30 km", style = MaterialTheme.typography.labelSmall)
                    }
                }
            }
        }

        Button(
            onClick = onStartGeneration,
            enabled = centerPoint != null,
            modifier = Modifier
                .fillMaxWidth()
                .height(54.dp),
        ) {
            Icon(imageVector = Icons.Default.PlayArrow, contentDescription = null)
            Spacer(modifier = Modifier.width(8.dp))
            Text("Generate Routes", style = MaterialTheme.typography.titleMedium)
        }
    }
}
package routor.src.utils

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.view.animation.LinearInterpolator
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import org.maplibre.android.MapLibre
import org.maplibre.android.WellKnownTileServer
import org.maplibre.android.camera.CameraUpdateFactory
import org.maplibre.android.geometry.LatLng
import org.maplibre.android.geometry.LatLngBounds
import org.maplibre.android.maps.MapView
import org.maplibre.android.maps.Style
import org.maplibre.android.style.expressions.Expression
import org.maplibre.android.style.layers.CircleLayer
import org.maplibre.android.style.layers.LineLayer
import org.maplibre.android.style.layers.Property
import org.maplibre.android.style.layers.PropertyFactory
import org.maplibre.android.style.layers.SymbolLayer
import org.maplibre.android.style.sources.GeoJsonSource
import org.maplibre.geojson.Feature
import org.maplibre.geojson.FeatureCollection
import org.maplibre.geojson.LineString
import org.maplibre.geojson.Point
import routor.R

object MapHelper {
    private const val MAP_STYLE_URL = "https://tiles.openfreemap.org/styles/liberty"
    private const val USER_BORDER_LAYER_ID = "user-border-layer"
    private const val USER_LAYER_ID = "user-layer"
    private const val USER_SOURCE_ID = "user-source"
    private const val ROUTE_SOURCE_ID = "route-source"
    private const val ROUTE_LAYER_ID = "route-layer"
    private const val START_ICON_ID = "start-icon"
    private const val START_SOURCE_ID = "start-source"
    private const val START_LAYER_ID = "start-layer"
    private const val END_ICON_ID = "end-icon"
    private const val END_SOURCE_ID = "end-source"
    private const val END_LAYER_ID = "end-layer"
    private const val ARROW_ICON_ID = "route-arrow-icon"
    private const val ARROW_SOURCE_ID = "route-arrow-source"
    private const val ARROW_LAYER_ID = "route-arrow-layer"
    private const val PLANNED_ROUTE_SOURCE_ID = "planned-route-source"
    private const val PLANNED_ROUTE_LAYER_ID = "planned-route-layer"
    private const val PLANNED_ARROW_SOURCE_ID = "planned-arrow-source"
    private const val PLANNED_ARROW_LAYER_ID = "planned-arrow-layer"

    private fun init(context: Context) {
        MapLibre.getInstance(context, null, WellKnownTileServer.MapLibre)
    }

    private fun getBitmapFromVectorDrawable(context: Context, drawableId: Int): Bitmap {
        val drawable = ContextCompat.getDrawable(context, drawableId)!!
        val bitmap = Bitmap.createBitmap(
            drawable.intrinsicWidth,
            drawable.intrinsicHeight,
            Bitmap.Config.ARGB_8888
        )
        val canvas = Canvas(bitmap)
        drawable.setBounds(0, 0, canvas.width, canvas.height)
        drawable.draw(canvas)
        return bitmap
    }

    private fun setupUserLocationLayer(style: Style) {
        val emptySource = GeoJsonSource(USER_SOURCE_ID)
        style.addSource(emptySource)

        val borderLayer = CircleLayer(USER_BORDER_LAYER_ID, USER_SOURCE_ID).apply {
            setProperties(
                PropertyFactory.circleRadius(9f),
                PropertyFactory.circleColor(android.graphics.Color.WHITE),
                PropertyFactory.circlePitchAlignment(Property.CIRCLE_PITCH_ALIGNMENT_MAP)
            )
        }

        val dotLayer = CircleLayer(USER_LAYER_ID, USER_SOURCE_ID).apply {
            setProperties(
                PropertyFactory.circleRadius(6.5f),
                PropertyFactory.circleColor(android.graphics.Color.parseColor("#4285F4")),
                PropertyFactory.circlePitchAlignment(Property.CIRCLE_PITCH_ALIGNMENT_MAP)
            )
        }

        style.addLayer(borderLayer)
        style.addLayerAbove(dotLayer, USER_BORDER_LAYER_ID)
    }

    private fun setupRouteLayer(style: Style) {
        val geoJsonSource = GeoJsonSource(ROUTE_SOURCE_ID)
        style.addSource(geoJsonSource)

        val lineLayer = LineLayer(ROUTE_LAYER_ID, ROUTE_SOURCE_ID)
        lineLayer.setProperties(
            PropertyFactory.lineColor(android.graphics.Color.parseColor("#4285F4")),
            PropertyFactory.lineWidth(5f),
            PropertyFactory.lineJoin(Property.LINE_JOIN_ROUND),
            PropertyFactory.lineCap(Property.LINE_CAP_ROUND),
            PropertyFactory.lineOpacity(0.8f)
        )

        if (style.getLayer(USER_BORDER_LAYER_ID) != null) {
            style.addLayerBelow(lineLayer, USER_BORDER_LAYER_ID)
        } else {
            style.addLayer(lineLayer)
        }
    }

    private fun setupRouteStartLayer(style: Style, context: Context) {
        val bitmap = getBitmapFromVectorDrawable(context, R.drawable.route_begin_dot)
        style.addImage(START_ICON_ID, bitmap)

        val emptySource = GeoJsonSource(START_SOURCE_ID)
        style.addSource(emptySource)

        val symbolLayer = SymbolLayer(START_LAYER_ID, START_SOURCE_ID)
        symbolLayer.setProperties(
            PropertyFactory.iconImage(START_ICON_ID),
            PropertyFactory.iconAllowOverlap(true),
            PropertyFactory.iconIgnorePlacement(true),
            PropertyFactory.iconRotationAlignment(Property.ICON_ROTATION_ALIGNMENT_VIEWPORT),
            PropertyFactory.iconPitchAlignment(Property.ICON_PITCH_ALIGNMENT_MAP),
            PropertyFactory.iconKeepUpright(false)
        )

        style.addLayerAbove(symbolLayer, ROUTE_LAYER_ID)
    }

    private fun setupRouteEndLayer(style: Style, context: Context) {
        val bitmap = getBitmapFromVectorDrawable(context, R.drawable.route_end_dot)
        style.addImage(END_ICON_ID, bitmap)

        val emptySource = GeoJsonSource(END_SOURCE_ID)
        style.addSource(emptySource)

        val symbolLayer = SymbolLayer(END_LAYER_ID, END_SOURCE_ID)
        symbolLayer.setProperties(
            PropertyFactory.iconImage(END_ICON_ID),
            PropertyFactory.iconAllowOverlap(true),
            PropertyFactory.iconIgnorePlacement(true),
            PropertyFactory.iconRotationAlignment(Property.ICON_ROTATION_ALIGNMENT_VIEWPORT),
            PropertyFactory.iconPitchAlignment(Property.ICON_PITCH_ALIGNMENT_MAP),
            PropertyFactory.iconKeepUpright(false)
        )

        style.addLayerAbove(symbolLayer, ROUTE_LAYER_ID)
    }

    private fun createArrowBitmap(): Bitmap {
        val size = 48
        val bitmap = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bitmap)

        val borderPaint = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
            color = android.graphics.Color.parseColor("#1A73E8")
            style = android.graphics.Paint.Style.FILL_AND_STROKE
            strokeWidth = 4f
            strokeJoin = android.graphics.Paint.Join.ROUND
        }

        val fillPaint = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
            color = android.graphics.Color.WHITE
            style = android.graphics.Paint.Style.FILL
        }

        val path = android.graphics.Path().apply {
            moveTo(size / 2f, 6f)
            lineTo(size - 10f, size - 8f)
            lineTo(size / 2f, size - 16f)
            lineTo(10f, size - 8f)
            close()
        }

        canvas.drawPath(path, borderPaint)
        canvas.drawPath(path, fillPaint)
        return bitmap
    }

    private fun setupRouteArrowsLayer(style: Style) {
        style.addImage(ARROW_ICON_ID, createArrowBitmap())

        val emptySource = GeoJsonSource(ARROW_SOURCE_ID)
        style.addSource(emptySource)

        val symbolLayer = SymbolLayer(ARROW_LAYER_ID, ARROW_SOURCE_ID).apply {
            setProperties(
                PropertyFactory.iconImage(ARROW_ICON_ID),
                PropertyFactory.iconRotate(Expression.get("bearing")),
                PropertyFactory.iconRotationAlignment(Property.ICON_ROTATION_ALIGNMENT_MAP),
                PropertyFactory.iconPitchAlignment(Property.ICON_PITCH_ALIGNMENT_MAP),
                PropertyFactory.iconKeepUpright(false),
                PropertyFactory.iconAllowOverlap(true),
                PropertyFactory.iconIgnorePlacement(true)
            )
        }

        style.addLayerAbove(symbolLayer, ROUTE_LAYER_ID)
    }

    private fun setupPlannedRouteLayer(style: Style) {
        style.addSource(GeoJsonSource(PLANNED_ROUTE_SOURCE_ID))

        val lineLayer = LineLayer(PLANNED_ROUTE_LAYER_ID, PLANNED_ROUTE_SOURCE_ID).apply {
            setProperties(
                PropertyFactory.lineColor(android.graphics.Color.parseColor("#7E57C2")),
                PropertyFactory.lineWidth(5f),
                PropertyFactory.lineDasharray(arrayOf(2f, 1.5f)),
                PropertyFactory.lineJoin(Property.LINE_JOIN_ROUND),
                PropertyFactory.lineCap(Property.LINE_CAP_ROUND),
                PropertyFactory.lineOpacity(0.75f)
            )
        }

        if (style.getLayer(ROUTE_LAYER_ID) != null) {
            style.addLayerBelow(lineLayer, ROUTE_LAYER_ID)
        } else {
            style.addLayer(lineLayer)
        }

        if (style.getImage(ARROW_ICON_ID) == null) {
            style.addImage(ARROW_ICON_ID, createArrowBitmap())
        }
        style.addSource(GeoJsonSource(PLANNED_ARROW_SOURCE_ID))
        val arrowLayer = SymbolLayer(PLANNED_ARROW_LAYER_ID, PLANNED_ARROW_SOURCE_ID).apply {
            setProperties(
                PropertyFactory.iconImage(ARROW_ICON_ID),
                PropertyFactory.iconRotate(Expression.get("bearing")),
                PropertyFactory.iconRotationAlignment(Property.ICON_ROTATION_ALIGNMENT_MAP),
                PropertyFactory.iconPitchAlignment(Property.ICON_PITCH_ALIGNMENT_MAP),
                PropertyFactory.iconKeepUpright(false),
                PropertyFactory.iconAllowOverlap(true),
                PropertyFactory.iconIgnorePlacement(true)
            )
        }
        style.addLayerAbove(arrowLayer, PLANNED_ROUTE_LAYER_ID)
    }

    private fun getMapView(context: Context, hasUserLocation: Boolean): MapView {
        init(context)
        val mapView = MapView(context)

        mapView.getMapAsync { map ->
            map.setStyle(MAP_STYLE_URL) { style ->
                if (hasUserLocation) {
                    setupUserLocationLayer(style)
                }

                setupRouteLayer(style)
                setupRouteArrowsLayer(style)
                setupPlannedRouteLayer(style)
                setupRouteStartLayer(style, context)

                if (!hasUserLocation) {
                    setupRouteEndLayer(style, context)
                }
            }

            map.uiSettings.apply {
                isCompassEnabled = true
                isRotateGesturesEnabled = true
                isTiltGesturesEnabled = false
                setCompassMargins(50, 300, 50, 50)
            }

            map.addOnCameraMoveListener {}
        }

        return mapView
    }

    private fun buildDirectionArrows(
        points: List<LatLng>,
        fractions: List<Double> = listOf(1.0 / 8.0, 3.0 / 8.0, 5.0 / 8.0, 7.0 / 8.0)
    ): FeatureCollection {
        if (points.size < 2) return FeatureCollection.fromFeatures(emptyList())

        val cumulativeDistances = DoubleArray(points.size)
        var totalDistance = 0.0
        for (i in 1 until points.size) {
            totalDistance += points[i - 1].distanceTo(points[i])
            cumulativeDistances[i] = totalDistance
        }

        if (totalDistance <= 0.0) return FeatureCollection.fromFeatures(emptyList())

        val features = fractions.mapNotNull { fraction ->
            val targetDist = totalDistance * fraction
            val segIndex = (1 until cumulativeDistances.size)
                .firstOrNull { cumulativeDistances[it] >= targetDist }
                ?: return@mapNotNull null

            val segStart = points[segIndex - 1]
            val segEnd = points[segIndex]
            val segStartDist = cumulativeDistances[segIndex - 1]
            val segLength = cumulativeDistances[segIndex] - segStartDist

            val ratio = if (segLength > 0.0) (targetDist - segStartDist) / segLength else 0.0
            val lat = segStart.latitude + (segEnd.latitude - segStart.latitude) * ratio
            val lon = segStart.longitude + (segEnd.longitude - segStart.longitude) * ratio

            val feature = Feature.fromGeometry(Point.fromLngLat(lon, lat))
            feature.addNumberProperty("bearing", calculateBearing(segStart, segEnd))
            feature
        }

        return FeatureCollection.fromFeatures(features)
    }

    private fun calculateBearing(from: LatLng, to: LatLng): Double {
        val lat1 = Math.toRadians(from.latitude)
        val lon1 = Math.toRadians(from.longitude)
        val lat2 = Math.toRadians(to.latitude)
        val lon2 = Math.toRadians(to.longitude)
        val dLon = lon2 - lon1

        val y = kotlin.math.sin(dLon) * kotlin.math.cos(lat2)
        val x = kotlin.math.cos(lat1) * kotlin.math.sin(lat2) -
                kotlin.math.sin(lat1) * kotlin.math.cos(lat2) * kotlin.math.cos(dLon)

        return (Math.toDegrees(kotlin.math.atan2(y, x)) + 360.0) % 360.0
    }

    fun getMainScreenMapView(context: Context): MapView {
        return getMapView(
            context = context,
            hasUserLocation = true
        )
    }

    fun getRouteScreenMapView(context: Context): MapView {
        return getMapView(
            context = context,
            hasUserLocation = false
        )
    }

    @Composable
    fun SetupMapLifecycleEvents(mapView: MapView) {
        LifecycleEventEffect(Lifecycle.Event.ON_CREATE) { mapView.onCreate(null) }
        LifecycleEventEffect(Lifecycle.Event.ON_START) { mapView.onStart() }
        LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { mapView.onResume() }
        LifecycleEventEffect(Lifecycle.Event.ON_PAUSE) { mapView.onPause() }
        LifecycleEventEffect(Lifecycle.Event.ON_STOP) { mapView.onStop() }

        DisposableEffect(mapView) {
            onDispose {
                mapView.onStop()
                mapView.onDestroy()
            }
        }
    }

    fun centerCameraOnUserLocation(mapView: MapView, userLocation: LatLng) {
        mapView.getMapAsync { map ->
            val cameraUpdate = CameraUpdateFactory.newLatLngZoom(userLocation, 15.0)
            map.animateCamera(cameraUpdate, 1000)
        }
    }

    fun updateUserLocation(mapView: MapView, newLocation: LatLng) {
        mapView.getMapAsync { map ->
            val style = map.style ?: return@getMapAsync
            val userSource = style.getSourceAs<GeoJsonSource>(USER_SOURCE_ID) ?: return@getMapAsync

            val oldAnimator = mapView.getTag(R.id.map_animator_tag) as? ValueAnimator
            val newAnimator = animateLocation(userSource, oldAnimator, newLocation)
            mapView.setTag(R.id.map_animator_tag, newAnimator)
        }
    }

    private fun animateLocation(
        userSource: GeoJsonSource,
        oldAnimator: ValueAnimator?,
        destPoint: LatLng,
        routeSource: GeoJsonSource? = null,
        previousRoutePoints: List<Point> = emptyList()
    ): ValueAnimator? {
        val lastFeature = userSource.querySourceFeatures(null).firstOrNull()
        val lastPoint = lastFeature?.geometry() as? Point

        if (lastPoint == null) {
            val point = Point.fromLngLat(destPoint.longitude, destPoint.latitude)
            userSource.setGeoJson(Feature.fromGeometry(point))
            return null
        }

        oldAnimator?.cancel()

        val newAnimator = ValueAnimator.ofFloat(0f, 1f).apply {
            duration = 1000
            interpolator = LinearInterpolator()

            addUpdateListener { animation ->
                val fraction = animation.animatedValue as Float

                val lon = lastPoint.longitude() + (destPoint.longitude - lastPoint.longitude()) * fraction
                val lat = lastPoint.latitude() + (destPoint.latitude - lastPoint.latitude()) * fraction
                val intermediatePoint = Point.fromLngLat(lon, lat)

                userSource.setGeoJson(Feature.fromGeometry(intermediatePoint))

                if (routeSource != null) {
                    val updatedRoute = previousRoutePoints + intermediatePoint
                    routeSource.setGeoJson(Feature.fromGeometry(LineString.fromLngLats(updatedRoute)))
                }
            }
            start()
        }
        return newAnimator
    }

    fun updateRoute(mapView: MapView, points: List<LatLng>) {
        mapView.getMapAsync { map ->
            val style = map.style ?: return@getMapAsync
            val routeSource = style.getSourceAs<GeoJsonSource>(ROUTE_SOURCE_ID) ?: return@getMapAsync
            val startSource = style.getSourceAs<GeoJsonSource>(START_SOURCE_ID) ?: return@getMapAsync
            val userSource = style.getSourceAs<GeoJsonSource>(USER_SOURCE_ID) ?: return@getMapAsync

            if (points.isEmpty()) {
                clearRoute(mapView)
                return@getMapAsync
            }

            val firstPoint = Point.fromLngLat(points.first().longitude, points.first().latitude)
            startSource.setGeoJson(Feature.fromGeometry(firstPoint))

            if (points.size >= 2) {
                val mapboxPoints = points.map { Point.fromLngLat(it.longitude, it.latitude) }
                val previousPoints = mapboxPoints.dropLast(1)

                val oldAnimator = mapView.getTag(R.id.map_animator_tag) as? ValueAnimator
                val newAnimator = animateLocation(
                    userSource = userSource,
                    oldAnimator = oldAnimator,
                    destPoint = points.last(),
                    routeSource = routeSource,
                    previousRoutePoints = previousPoints
                )
                mapView.setTag(R.id.map_animator_tag, newAnimator)
            }
        }
    }

    fun clearRoute(mapView: MapView) {
        mapView.getMapAsync { map ->
            map.getStyle { style ->
                val routeSource = style.getSourceAs<GeoJsonSource>(ROUTE_SOURCE_ID)
                val startSource = style.getSourceAs<GeoJsonSource>(START_SOURCE_ID)
                val endSource = style.getSourceAs<GeoJsonSource>(END_SOURCE_ID)

                routeSource?.setGeoJson(FeatureCollection.fromFeatures(emptyList()))
                startSource?.setGeoJson(FeatureCollection.fromFeatures(emptyList()))
                endSource?.setGeoJson(FeatureCollection.fromFeatures(emptyList()))

                style.getSourceAs<GeoJsonSource>(ARROW_SOURCE_ID)
                    ?.setGeoJson(FeatureCollection.fromFeatures(emptyList()))
            }
        }
    }

    fun displayFullRoute(mapView: MapView, points: List<LatLng>) {
        mapView.getMapAsync { map ->
            map.getStyle { style ->
                val routeSource = style.getSourceAs<GeoJsonSource>(ROUTE_SOURCE_ID) ?: return@getStyle
                val startSource = style.getSourceAs<GeoJsonSource>(START_SOURCE_ID) ?: return@getStyle
                val endSource = style.getSourceAs<GeoJsonSource>(END_SOURCE_ID) ?: return@getStyle
                val arrowSource = style.getSourceAs<GeoJsonSource>(ARROW_SOURCE_ID)

                if (points.isEmpty()) {
                    clearRoute(mapView)
                    return@getStyle
                }

                val firstPoint = Point.fromLngLat(points.first().longitude, points.first().latitude)
                startSource.setGeoJson(Feature.fromGeometry(firstPoint))

                val lastPoint = Point.fromLngLat(points.last().longitude, points.last().latitude)
                endSource.setGeoJson(Feature.fromGeometry(lastPoint))

                if (points.size >= 2) {
                    val mapboxPoints = points.map { Point.fromLngLat(it.longitude, it.latitude) }
                    routeSource.setGeoJson(Feature.fromGeometry(LineString.fromLngLats(mapboxPoints)))
                    arrowSource?.setGeoJson(buildDirectionArrows(points))
                } else {
                    arrowSource?.setGeoJson(FeatureCollection.fromFeatures(emptyList()))
                }
            }
        }
    }

    @JvmName("displayFullRouteFromPoints")
    fun displayFullRoute(mapView: MapView, points: List<routor.src.data.types.Point>) {
        displayFullRoute(mapView, points.map { LatLng(it.latitude, it.longitude) })
    }

    fun zoomToRoute(mapView: MapView, points: List<LatLng>, paddingPx: Int = 150) {
        if (points.size < 2) return

        mapView.getMapAsync { map ->
            val builder = LatLngBounds.Builder()
            points.forEach { builder.include(it) }

            try {
                val bounds = builder.build()
                val cameraUpdate = CameraUpdateFactory.newLatLngBounds(bounds, paddingPx)
                map.animateCamera(cameraUpdate, 700)
            } catch (e: Exception) {
                e.printStackTrace()
            }
        }
    }

    fun displayPlannedRoute(mapView: MapView, points: List<LatLng>) {
        mapView.getMapAsync { map ->
            map.getStyle { style ->
                val routeSource = style.getSourceAs<GeoJsonSource>(PLANNED_ROUTE_SOURCE_ID) ?: return@getStyle
                val arrowSource = style.getSourceAs<GeoJsonSource>(PLANNED_ARROW_SOURCE_ID)

                if (points.size < 2) {
                    routeSource.setGeoJson(FeatureCollection.fromFeatures(emptyList()))
                    arrowSource?.setGeoJson(FeatureCollection.fromFeatures(emptyList()))
                    return@getStyle
                }

                val mapboxPoints = points.map { Point.fromLngLat(it.longitude, it.latitude) }
                routeSource.setGeoJson(Feature.fromGeometry(LineString.fromLngLats(mapboxPoints)))
                arrowSource?.setGeoJson(buildDirectionArrows(points))
            }
        }
    }

    fun getPickerMapView(
        context: Context,
        onPointSelected: (LatLng) -> Unit
    ): MapView {
        val mapView = getMapView(
            context = context,
            hasUserLocation = false
        )

        mapView.getMapAsync { map ->
            map.addOnMapClickListener { latLng ->
                displayStartPoint(mapView, latLng, moveCamera = false)
                onPointSelected(latLng)
                true
            }
        }

        return mapView
    }

    fun displayStartPoint(
        mapView: MapView,
        point: LatLng,
        moveCamera: Boolean = false
    ) {
        mapView.getMapAsync { map ->
            map.getStyle { style ->
                val startSource = style.getSourceAs<GeoJsonSource>(START_SOURCE_ID) ?: return@getStyle
                val geoJsonPoint = Point.fromLngLat(point.longitude, point.latitude)
                startSource.setGeoJson(Feature.fromGeometry(geoJsonPoint))
            }

            if (moveCamera) {
                val zoom = if (map.cameraPosition.zoom < 12.0) 14.0 else map.cameraPosition.zoom
                map.animateCamera(CameraUpdateFactory.newLatLngZoom(point, zoom), 600)
            }
        }
    }
}
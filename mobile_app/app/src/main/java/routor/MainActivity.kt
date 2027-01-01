package routor

import android.Manifest
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.IBinder
import android.provider.Settings
import android.util.Log
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Scaffold
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import routor.src.screens.LocationRequiredScreen
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import dagger.hilt.android.AndroidEntryPoint
import kotlinx.coroutines.flow.MutableStateFlow
import routor.src.location.LocationService
import routor.src.navigation.NavigationController
import routor.src.notifications.MyFirebaseMessagingService
import routor.src.state.GenerationsInfoHolder
import routor.ui.theme.RoutorTheme
import javax.inject.Inject

@AndroidEntryPoint
class MainActivity : ComponentActivity() {

    @Inject
    lateinit var generationsInfoHolder: GenerationsInfoHolder

    private lateinit var locationService: LocationService
    private var isLocationServiceBound: Boolean = false

    private val openGenerationsEvent = MutableStateFlow(false)
    private val locationPermissionGranted = MutableStateFlow(false)

    private val locationPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { results ->
        val hasLocation = hasLocationPermission()
        locationPermissionGranted.value = hasLocation

        if (hasLocation) {
            bindLocationServiceIfNeeded()
        }

        val notificationsGranted = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            results[Manifest.permission.POST_NOTIFICATIONS] ?: false
        } else {
            true
        }

        Log.d(
            "MainActivity",
            "Permissions result -> hasLocation=$hasLocation, notificationsGranted=$notificationsGranted, raw=$results"
        )
    }

    // LOCATION SERVICE

    private val connection = object : ServiceConnection {
        override fun onServiceConnected(className: ComponentName?, service: IBinder?) {
            val binder = service as LocationService.LocationBinder
            locationService = binder.getService()
            isLocationServiceBound = true

            Toast.makeText(this@MainActivity, "Service is running", Toast.LENGTH_SHORT).show()
        }

        override fun onServiceDisconnected(className: ComponentName?) {
            isLocationServiceBound = false
        }
    }

    private fun bindLocationServiceIfNeeded() {
        if (!hasLocationPermission() || isLocationServiceBound) return
        Intent(this, LocationService::class.java).also { intent ->
            bindService(intent, connection, Context.BIND_AUTO_CREATE)
        }
    }

    private fun unbindLocationServiceIfNeeded() {
        if (isLocationServiceBound) {
            unbindService(connection)
            isLocationServiceBound = false
        }
    }

    // PERMISSIONS RESPONSIBILITY

    private fun hasLocationPermission(): Boolean {
        val fineGranted = ContextCompat.checkSelfPermission(
            this,
            Manifest.permission.ACCESS_FINE_LOCATION
        ) == PackageManager.PERMISSION_GRANTED
        val coarseGranted = ContextCompat.checkSelfPermission(
            this,
            Manifest.permission.ACCESS_COARSE_LOCATION
        ) == PackageManager.PERMISSION_GRANTED
        return fineGranted || coarseGranted
    }

    private fun requiredPermissions(): Array<String> = buildList {
        add(Manifest.permission.ACCESS_COARSE_LOCATION)
        add(Manifest.permission.ACCESS_FINE_LOCATION)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            add(Manifest.permission.POST_NOTIFICATIONS)
        }
    }.toTypedArray()

    private fun requestMissingPermissionsIfNeeded() {
        val missing = requiredPermissions().filter { permission ->
            ContextCompat.checkSelfPermission(this, permission) != PackageManager.PERMISSION_GRANTED
        }
        if (missing.isNotEmpty()) {
            locationPermissionLauncher.launch(missing.toTypedArray())
        }
    }

    private fun openAppSettings() {
        val intent = Intent(
            Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
            Uri.fromParts("package", packageName, null)
        )
        startActivity(intent)
    }

    // NOTIFICATION INTENT

    private fun handleNotificationIntent(intent: Intent?) {
        val safeIntent = intent ?: return

        val taskId = (
                safeIntent.getStringExtra(MyFirebaseMessagingService.EXTRA_TASK_ID)
                    ?: safeIntent.getStringExtra("taskId")
                )?.takeIf { it.isNotBlank() }

        val openGenerationsFlag = safeIntent.getBooleanExtra(
            MyFirebaseMessagingService.EXTRA_OPEN_GENERATIONS,
            false
        ) || safeIntent.getStringExtra("openGenerations").equals("true", ignoreCase = true)

        val shouldOpenGenerations = openGenerationsFlag || taskId != null
        if (!shouldOpenGenerations) return

        if (taskId != null) {
            generationsInfoHolder.setTaskId(taskId)
        }

        openGenerationsEvent.value = true

        safeIntent.removeExtra(MyFirebaseMessagingService.EXTRA_OPEN_GENERATIONS)
        safeIntent.removeExtra(MyFirebaseMessagingService.EXTRA_TASK_ID)
        safeIntent.removeExtra("taskId")
        safeIntent.removeExtra("openGenerations")
    }

    // MAIN

    override fun onStart() {
        super.onStart()
        val hasLocation = hasLocationPermission()
        locationPermissionGranted.value = hasLocation
        if (hasLocation) {
            bindLocationServiceIfNeeded()
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val hasLocation = hasLocationPermission()
        locationPermissionGranted.value = hasLocation
        if (!hasLocation) {
            requestMissingPermissionsIfNeeded()
        }

        handleNotificationIntent(intent)

        enableEdgeToEdge()
        setContent {
            val shouldNavigateToGenerations by openGenerationsEvent.collectAsStateWithLifecycle()
            val isLocationGranted by locationPermissionGranted.collectAsStateWithLifecycle()

            RoutorTheme {
                if (!isLocationGranted) {
                    val canShowRationale =
                        ActivityCompat.shouldShowRequestPermissionRationale(
                            this@MainActivity,
                            Manifest.permission.ACCESS_FINE_LOCATION
                        ) || ActivityCompat.shouldShowRequestPermissionRationale(
                            this@MainActivity,
                            Manifest.permission.ACCESS_COARSE_LOCATION
                        )

                    Scaffold(modifier = Modifier.fillMaxSize()) { innerPadding ->
                        LocationRequiredScreen(
                            modifier = Modifier.padding(innerPadding),
                            canShowRationale = canShowRationale,
                            onRequestPermission = { requestMissingPermissionsIfNeeded() },
                            onOpenSettings = { openAppSettings() },
                            onExitApp = { finishAffinity() }
                        )
                    }
                } else {
                    NavigationController(
                        openGenerationsFromNotification = shouldNavigateToGenerations,
                        onNotificationNavigationConsumed = { openGenerationsEvent.value = false }
                    )
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleNotificationIntent(intent)
    }

    override fun onStop() {
        super.onStop()
        unbindLocationServiceIfNeeded()
    }
}
package routor.src.notifications

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ProcessLifecycleOwner
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import dagger.hilt.android.AndroidEntryPoint
import routor.MainActivity
import routor.R
import routor.src.state.GenerationsInfoHolder
import javax.inject.Inject

@AndroidEntryPoint
class MyFirebaseMessagingService : FirebaseMessagingService() {

    @Inject
    lateinit var generationsInfoHolder: GenerationsInfoHolder

    override fun onMessageReceived(remoteMessage: RemoteMessage) {
        super.onMessageReceived(remoteMessage)

        val taskId = remoteMessage.data["taskId"]?.takeIf { it.isNotBlank() }
        if (taskId != null) {
            generationsInfoHolder.setTaskId(taskId)
        }

        if (isAppInForeground()) {
            return
        }

        val title = remoteMessage.notification?.title
            ?: remoteMessage.data["title"]
            ?: "Routor"
        val body = remoteMessage.notification?.body
            ?: remoteMessage.data["body"]
            ?: "Your route is ready!"

        sendNotification(title = title, body = body, taskId = taskId)
    }

    private fun isAppInForeground(): Boolean {
        val lifecycleState = ProcessLifecycleOwner.get().lifecycle.currentState
        return lifecycleState.isAtLeast(Lifecycle.State.STARTED)
    }

    private fun createLargeIcon(): Bitmap? =
        BitmapFactory.decodeResource(applicationContext.resources, R.mipmap.routor_icon)

    private fun ensureNotificationChannel(notificationManager: NotificationManager) {
        if (notificationManager.getNotificationChannel(CHANNEL_ID) != null) return
        val channel = NotificationChannel(
            CHANNEL_ID,
            CHANNEL_NAME,
            NotificationManager.IMPORTANCE_DEFAULT
        )
        notificationManager.createNotificationChannel(channel)
    }

    private fun sendNotification(title: String, body: String, taskId: String?) {
        val intent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
            putExtra(EXTRA_OPEN_GENERATIONS, true)
            if (taskId != null) {
                putExtra(EXTRA_TASK_ID, taskId)
            }
        }

        val requestCode = taskId?.hashCode() ?: 0
        val pendingIntent = PendingIntent.getActivity(
            this,
            requestCode,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val notificationManager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        ensureNotificationChannel(notificationManager)

        val notification = NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_routor_notifications)
            .setLargeIcon(createLargeIcon())
            .setContentTitle(title)
            .setContentText(body)
            .setAutoCancel(true)
            .setContentIntent(pendingIntent)
            .build()

        notificationManager.notify(requestCode, notification)
    }

    override fun onNewToken(token: String) {
        super.onNewToken(token)
        Log.d("MyFirebaseMessagingService", "Device token: $token")
    }

    companion object {
        const val EXTRA_OPEN_GENERATIONS = "extra_open_generations"
        const val EXTRA_TASK_ID = "extra_task_id"
        private const val CHANNEL_ID = "routor_tasks_channel"
        private const val CHANNEL_NAME = "Routor_firebase"
    }
}
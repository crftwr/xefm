package dev.xefm.pocket

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder

/**
 * begin_background_work(): a foreground service while XeFM has work under way
 * (a copy, a transfer), so Android keeps the process when the app is out of
 * sight. Its notification says what is running and brings the app back.
 */
class WorkService : Service() {
    companion object {
        const val CHANNEL = "work"
        const val ID = 1
        fun channel(context: Context) {
            // Created every time: for a channel that exists, Android only
            // takes the new name, so it follows a change of the device's
            // language and keeps the user's own settings for it.
            val nm = context.getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(NotificationChannel(CHANNEL, context.getString(R.string.channel_work),
                NotificationManager.IMPORTANCE_LOW))
        }
        fun notification(context: Context, text: String): Notification {
            channel(context)
            val open = PendingIntent.getActivity(context, 0,
                Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
                PendingIntent.FLAG_IMMUTABLE)
            return Notification.Builder(context, CHANNEL)
                .setSmallIcon(android.R.drawable.stat_sys_upload)
                .setContentTitle("XeFM")
                .setContentText(text.ifEmpty { context.getString(R.string.work_default) })
                .setContentIntent(open)
                .setOngoing(true)
                .build()
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val n = notification(this, intent?.getStringExtra("text") ?: "")
        if (Build.VERSION.SDK_INT >= 29)
            startForeground(ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        else startForeground(ID, n)
        return START_NOT_STICKY
    }

    /** Android 15+: a dataSync service gets 6 hours in the background per
     *  24 hours, then this; not stopping within seconds is an exception in
     *  the app. The work goes on as long as Android keeps the process;
     *  bringing the app to the front resets the budget. */
    override fun onTimeout(startId: Int, fgsType: Int) {
        android.util.Log.w("WorkService", "background time used up; foreground service stopped")
        stopSelf()
    }
}

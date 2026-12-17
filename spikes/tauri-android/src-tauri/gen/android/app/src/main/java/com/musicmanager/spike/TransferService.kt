package com.musicmanager.spike

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * dataSync foreground service that outlives the webview while the Rust
 * download runs. It polls the progress file Rust writes, updates the
 * notification, samples screen state, and stops itself once Rust marks the
 * transfer done. No JNI is involved in either direction.
 */
class TransferService : Service() {
    private lateinit var stateDir: File
    private var wakeLock: PowerManager.WakeLock? = null
    private var monitor: Thread? = null
    private var startedAt = 0L

    override fun onCreate() {
        super.onCreate()
        val manager = getSystemService(NotificationManager::class.java)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            manager.createNotificationChannel(
                NotificationChannel(CHANNEL, "Transfers", NotificationManager.IMPORTANCE_LOW)
            )
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        stateDir = File(intent?.getStringExtra("stateDir") ?: filesDir.absolutePath)
        val title = intent?.getStringExtra("title") ?: "Transfer"
        val notification = buildNotification(title, 0, 0)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
            )
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
        val power = getSystemService(Context.POWER_SERVICE) as PowerManager
        wakeLock = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "musicmanager:transfer")
            .apply { acquire(30 * 60 * 1000L) }
        startedAt = System.currentTimeMillis()
        monitor = Thread { monitorLoop(title) }.also { it.start() }
        return START_NOT_STICKY
    }

    private fun monitorLoop(title: String) {
        val samples = JSONArray()
        var running = true
        while (running) {
            val progress = readJson(File(stateDir, "transfer-progress.json"))
            val done = progress?.optBoolean("done", false) ?: false
            val bytes = progress?.optLong("bytes_on_disk", 0L) ?: 0L
            val total = progress?.optLong("total_size", 0L) ?: 0L
            val interactive =
                (getSystemService(Context.POWER_SERVICE) as PowerManager).isInteractive
            samples.put(
                JSONObject()
                    .put("at_ms", System.currentTimeMillis())
                    .put("interactive", interactive)
                    .put("bytes", bytes)
            )
            val manager = getSystemService(NotificationManager::class.java)
            manager.notify(NOTIFICATION_ID, buildNotification(title, bytes, total))
            writeState(running = true, samples = samples, progress = progress)
            if (done) {
                running = false
            } else {
                Thread.sleep(POLL_MS)
            }
        }
        val progress = readJson(File(stateDir, "transfer-progress.json"))
        writeState(running = false, samples = samples, progress = progress)
        wakeLock?.release()
        wakeLock = null
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun writeState(running: Boolean, samples: JSONArray, progress: JSONObject?) {
        val state = JSONObject()
            .put("service_running", running)
            .put("started_at_ms", startedAt)
            .put("updated_at_ms", System.currentTimeMillis())
            .put("wake_lock", wakeLock?.isHeld ?: false)
            .put("samples", samples)
            .put("progress", progress ?: JSONObject.NULL)
        val target = File(stateDir, "service-state.json")
        val temp = File(stateDir, "service-state.json.tmp")
        temp.writeText(state.toString())
        temp.renameTo(target)
    }

    private fun readJson(file: File): JSONObject? =
        if (file.isFile) {
            try {
                JSONObject(file.readText())
            } catch (_: Exception) {
                null
            }
        } else {
            null
        }

    private fun buildNotification(title: String, bytes: Long, total: Long): Notification {
        val builder =
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                Notification.Builder(this, CHANNEL)
            } else {
                Notification.Builder(this)
            }
        val text =
            if (total > 0) "$bytes / $total bytes (${bytes * 100 / total}%)"
            else "$bytes bytes"
        return builder
            .setContentTitle(title)
            .setContentText(text)
            .setSmallIcon(android.R.drawable.stat_sys_download)
            .setOngoing(true)
            .setProgress(if (total > 0) 100 else 0, if (total > 0) (bytes * 100 / total).toInt() else 0, total <= 0)
            .build()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        private const val CHANNEL = "transfer"
        private const val NOTIFICATION_ID = 4242
        private const val POLL_MS = 2000L
    }
}

package com.musicmanager.spike

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.Settings
import app.tauri.annotation.Command
import app.tauri.annotation.InvokeArg
import app.tauri.annotation.TauriPlugin
import app.tauri.plugin.Invoke
import app.tauri.plugin.JSObject
import app.tauri.plugin.Plugin

@InvokeArg
class StartTransferArgs {
    var stateDir: String? = null
    var title: String? = null
}

@InvokeArg
class ShareArgs {
    var text: String? = null
}

/**
 * Tiny bridge for the Android-only pieces of the spike: the all-files-access
 * settings intent, its status, the foreground service, and sharing the report.
 */
@TauriPlugin(permissions = [])
class AllFilesPlugin(private val activity: Activity) : Plugin(activity) {
    @Command
    fun status(invoke: Invoke) {
        val result = JSObject()
        result.put("granted", Environment.isExternalStorageManager())
        result.put("sdk", Build.VERSION.SDK_INT)
        invoke.resolve(result)
    }

    @Command
    fun request(invoke: Invoke) {
        val intent = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            Intent(
                Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                Uri.parse("package:${activity.packageName}")
            )
        } else {
            Intent(
                Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                Uri.parse("package:${activity.packageName}")
            )
        }
        activity.startActivity(intent)
        invoke.resolve(JSObject())
    }

    @Command
    fun deviceInfo(invoke: Invoke) {
        val result = JSObject()
        result.put("model", Build.MODEL)
        result.put("manufacturer", Build.MANUFACTURER)
        result.put("release", Build.VERSION.RELEASE)
        result.put("sdk", Build.VERSION.SDK_INT)
        result.put("granted", Environment.isExternalStorageManager())
        result.put("filesDir", activity.filesDir.absolutePath)
        result.put("cacheDir", activity.cacheDir.absolutePath)
        result.put("storageDirectory", Environment.getExternalStorageDirectory().absolutePath)
        invoke.resolve(result)
    }

    @Command
    fun startTransfer(invoke: Invoke) {
        val args = invoke.parseArgs(StartTransferArgs::class.java)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            activity.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            activity.requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 4242)
        }
        val intent = Intent(activity, TransferService::class.java)
            .putExtra("stateDir", args.stateDir ?: activity.filesDir.absolutePath)
            .putExtra("title", args.title ?: "Transfer")
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            activity.startForegroundService(intent)
        } else {
            activity.startService(intent)
        }
        invoke.resolve(JSObject())
    }

    @Command
    fun stopTransfer(invoke: Invoke) {
        activity.stopService(Intent(activity, TransferService::class.java))
        invoke.resolve(JSObject())
    }

    @Command
    fun share(invoke: Invoke) {
        val args = invoke.parseArgs(ShareArgs::class.java)
        val send = Intent(Intent.ACTION_SEND)
            .setType("text/plain")
            .putExtra(Intent.EXTRA_TEXT, args.text ?: "")
        activity.startActivity(Intent.createChooser(send, "Share spike report"))
        invoke.resolve(JSObject())
    }
}

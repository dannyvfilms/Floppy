package app.floppy.nowplaying

import android.os.Build
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import androidx.core.content.ContextCompat
import com.google.android.gms.tasks.Tasks
import com.google.firebase.FirebaseApp
import com.google.firebase.messaging.FirebaseMessaging
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition
import org.json.JSONObject
import java.util.UUID
import java.util.concurrent.TimeUnit

class NowPlayingSurfaceModule : Module() {
  private val context get() = appContext.reactContext ?: throw IllegalStateException("No React context")
  private var checkInReceiver: BroadcastReceiver? = null

  private fun clear() {
    val previous = SurfaceStore.load(context)
    SurfaceStore.clear(context)
    if (previous != null) Thread { SurfaceStore.request(previous, "DELETE") }.start()
  }

  override fun definition() = ModuleDefinition {
    Name("NowPlayingSurface")
    Events("onCheckInChanged")
    OnStartObserving("onCheckInChanged") {
      val receiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) { sendEvent("onCheckInChanged") }
      }
      checkInReceiver = receiver
      ContextCompat.registerReceiver(context, receiver, IntentFilter(CHECKIN_CHANGED), ContextCompat.RECEIVER_NOT_EXPORTED)
    }
    OnStopObserving("onCheckInChanged") {
      checkInReceiver?.let { context.unregisterReceiver(it) }
      checkInReceiver = null
    }
    Function("createAccountNonce") { UUID.randomUUID().toString() }
    AsyncFunction("prepare") { accountKey: String ->
      var config = SurfaceStore.load(context)
      if (config != null && config.optString("accountKey") != accountKey) {
        clear()
        config = null
      }
      val token = try {
        if (FirebaseApp.getApps(context).isEmpty()) ""
        else Tasks.await(FirebaseMessaging.getInstance().token, 8, TimeUnit.SECONDS)
      } catch (_: Exception) { "" }
      mapOf("deviceId" to (config?.optString("deviceId") ?: UUID.randomUUID().toString()),
        "osMajor" to Build.VERSION.SDK_INT, "remoteStart" to token.isNotEmpty(), "fcmToken" to token)
    }
    AsyncFunction("configure") { json: String ->
      val config = JSONObject(json)
      val previous = SurfaceStore.load(context)
      if (previous?.optString("deviceId") != config.optString("deviceId")) SurfaceStore.clear(context)
      SurfaceStore.save(context, config)
    }
    AsyncFunction("sync") { json: String, localStart: Boolean ->
      if (localStart) {
        val state = try { JSONObject(json) } catch (_: Exception) { null }
        SurfaceNotification.apply(context, state)
        SurfaceNotification.ensureArtwork(context, state)
      }
    }
    AsyncFunction("state") {
      val config = SurfaceStore.load(context)
      (if (config != null) SurfaceStore.request(config, "GET") else null)?.toString() ?: "{}"
    }
    Function("mayRequestPermission") {
      val prefs = context.getSharedPreferences("floppy.now-playing.permission", 0)
      if (prefs.getBoolean("permissionAsked", false)) false
      else { prefs.edit().putBoolean("permissionAsked", true).apply(); true }
    }
    Function("clear") { clear() }
  }
}

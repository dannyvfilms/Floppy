package app.floppy.nowplaying

import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import org.json.JSONObject

class SurfaceMessagingService : FirebaseMessagingService() {
  override fun onNewToken(token: String) {
    Thread { SurfaceStore.report(this, JSONObject().put("fcmToken", token)) }.start()
  }

  override fun onMessageReceived(message: RemoteMessage) {
    val config = SurfaceStore.load(this) ?: return
    if (message.data["deviceId"] != config.optString("deviceId")) return
    val revision = message.data["revision"]?.toLongOrNull() ?: return
    val state = if (message.data["kind"] == "end") null else {
      try { JSONObject(message.data["state"] ?: return) } catch (_: Exception) { return }
    }
    SurfaceNotification.apply(this, state, revision)
    SurfaceNotification.ensureArtwork(this, state)
  }
}

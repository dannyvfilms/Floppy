package app.floppy.nowplaying

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import org.json.JSONObject

internal const val CHECKIN_CHANGED = "app.floppy.nowplaying.CHECKIN_CHANGED"

class SurfaceReceiver : BroadcastReceiver() {
  override fun onReceive(context: Context, intent: Intent) {
    val session = intent.getStringExtra("session") ?: return
    val prefs = SurfaceStore.prefs(context)
    if (prefs.getString("session", "") != session) return
    when (intent.getStringExtra("kind")) {
      "stale" -> SurfaceNotification.markStale(context, session)
      "dismiss" -> {
        prefs.edit().putString("dismissed", session).remove("session").apply()
        val pending = goAsync()
        Thread {
          try { SurfaceStore.report(context, JSONObject().put("dismissedSession", session)) }
          finally { pending.finish() }
        }.start()
      }
      "action" -> {
        val config = SurfaceStore.load(context) ?: return
        val action = intent.getStringExtra("action") ?: return
        val ref = intent.getStringExtra("ref") ?: return
        val pending = goAsync()
        Thread {
          try {
            val response = SurfaceStore.request(config, "POST", "actions/",
              JSONObject().put("action", action).put("actionRef", ref))
            val current = SurfaceStore.load(context)
            if (response != null && current?.optString("deviceId") == config.optString("deviceId")) {
              val state = response.optJSONObject("state")
              SurfaceNotification.apply(context, state)
              SurfaceNotification.ensureArtwork(context, state)
              context.sendBroadcast(Intent(CHECKIN_CHANGED).setPackage(context.packageName))
            }
          } finally { pending.finish() }
        }.start()
      }
    }
  }
}

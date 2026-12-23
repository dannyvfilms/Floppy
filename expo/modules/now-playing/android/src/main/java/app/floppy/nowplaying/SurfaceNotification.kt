package app.floppy.nowplaying

import android.app.AlarmManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Build
import android.util.Base64
import androidx.core.app.NotificationCompat
import org.json.JSONObject
import java.util.Locale

internal object SurfaceNotification {
  private const val channel = "now-playing"
  private const val notificationId = 4071
  private fun manager(context: Context) = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager

  private fun broadcast(context: Context, kind: String, session: String, action: String = "", ref: String = ""): PendingIntent {
    val intent = Intent(context, SurfaceReceiver::class.java).apply {
      data = Uri.parse("floppy-surface://$kind/$session/$action")
      putExtra("kind", kind); putExtra("session", session)
      putExtra("action", action); putExtra("ref", ref)
    }
    return PendingIntent.getBroadcast(context, 0, intent, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
  }

  fun remove(context: Context) { manager(context).cancel(notificationId) }

  internal fun shouldPromote(manualCheckIn: Boolean, stale: Boolean, sdk: Int) =
    manualCheckIn && !stale && sdk >= 36

  private fun clock(seconds: Long): String {
    val hours = seconds / 3600
    val minutes = (seconds % 3600) / 60
    return if (hours > 0) String.format(Locale.US, "%d:%02d:%02d", hours, minutes, seconds % 60)
      else String.format(Locale.US, "%d:%02d", minutes, seconds % 60)
  }

  fun ensureArtwork(context: Context, state: JSONObject?) {
    if (state == null) return
    val session = state.optString("sessionId")
    val key = state.optString("artworkKey")
    val config = SurfaceStore.load(context) ?: return
    if (key.isEmpty()) return
    val prefs = SurfaceStore.prefs(context)
    val previous = try { JSONObject(prefs.getString("state", "{}") ?: "{}") } catch (_: Exception) { return }
    if (previous.optString("sessionId") == session && previous.optString("displayArtworkKey") == key) return
    val bytes = SurfaceStore.artwork(config, session, key) ?: return
    val currentConfig = SurfaceStore.load(context) ?: return
    val current = try { JSONObject(prefs.getString("state", "{}") ?: "{}") } catch (_: Exception) { return }
    if (currentConfig.optString("deviceId") != config.optString("deviceId") ||
      prefs.getString("session", "") != session || current.optString("artworkKey") != key) return
    current.put("artwork", Base64.encodeToString(bytes, Base64.NO_WRAP))
    current.put("displayArtworkKey", key)
    apply(context, current)
  }

  @Synchronized fun apply(context: Context, state: JSONObject?, revision: Long? = null) {
    val config = SurfaceStore.load(context) ?: return
    val prefs = SurfaceStore.prefs(context)
    if (revision != null && revision <= prefs.getLong("revision", -1)) return
    if (revision != null) prefs.edit().putLong("revision", revision).apply()
    if (state == null) {
      remove(context)
      prefs.edit().remove("session").apply()
      return
    }
    val session = state.optString("sessionId")
    if (session.isEmpty() || prefs.getString("dismissed", "") == session) return
    val previous = try { JSONObject(prefs.getString("state", "{}") ?: "{}") } catch (_: Exception) { JSONObject() }
    if (previous.optString("sessionId") == session && previous.optString("artworkKey") == state.optString("artworkKey")) {
      if (previous.optString("displayArtworkKey") == state.optString("artworkKey") &&
        previous.optString("displayArtworkKey").isNotEmpty()) {
        state.put("artwork", previous.optString("artwork"))
        state.put("displayArtworkKey", previous.optString("displayArtworkKey"))
      } else if (state.optString("artwork").isEmpty()) {
        previous.optString("artwork").takeIf { it.isNotEmpty() }?.let { state.put("artwork", it) }
      }
    }
    val staleAt = state.optLong("staleAt")
    val stale = staleAt <= System.currentTimeMillis() / 1000
    val notifications = manager(context)
    if (Build.VERSION.SDK_INT >= 26) {
      notifications.createNotificationChannel(NotificationChannel(channel, "Now Playing", NotificationManager.IMPORTANCE_LOW))
    }
    val launch = Intent(Intent.ACTION_VIEW, Uri.parse("floppy-expo://now-playing?session=$session")).apply {
      setPackage(context.packageName)
      flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP
    }
    val open = PendingIntent.getActivity(context, 0, launch, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
    val episode = state.optString("episode")
    val duration = state.optLong("durationSeconds")
    val detail = listOf(episode, if (duration > 0) clock(duration) else "", if (stale) "Stale" else "")
      .filter { it.isNotEmpty() }.joinToString(" · ")
    val artwork = try {
      val bytes = Base64.decode(state.optString("artwork"), Base64.NO_WRAP)
      if (bytes.size in 2..(160 * 1024)) BitmapFactory.decodeByteArray(bytes, 0, bytes.size) else null
    } catch (_: Exception) { null }
    // Android only promotes system templates. The OS owns the card and chip
    // appearance, including artwork placement and available action space.
    val promote = shouldPromote(state.optBoolean("isManualCheckIn", false), stale, Build.VERSION.SDK_INT)
    val builder = NotificationCompat.Builder(context, channel)
      .setSmallIcon(android.R.drawable.ic_media_play)
      .setContentTitle(state.optString("title"))
      .setContentText(detail)
      .setContentIntent(open)
      .setDeleteIntent(broadcast(context, "dismiss", session))
      .setCategory(NotificationCompat.CATEGORY_PROGRESS)
      .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
      .setOngoing(!stale)
      .setOnlyAlertOnce(true)
      .setShowWhen(!stale)
      .setRequestPromotedOngoing(promote)
    if (artwork != null) builder.setLargeIcon(artwork)
    val elapsed = (state.optLong("offsetSeconds") + System.currentTimeMillis() / 1000 -
      state.optLong("updatedAt")).coerceAtLeast(0)
    if (promote && duration > 0) {
      val progress = (elapsed.coerceAtMost(duration) * 10000 / duration).toInt()
      builder.setStyle(NotificationCompat.ProgressStyle()
        .addProgressSegment(NotificationCompat.ProgressStyle.Segment(10000).setColor(0xff6366f1.toInt()))
        .setProgress(progress))
    } else {
      builder.setStyle(NotificationCompat.BigTextStyle().bigText(detail))
      if (!stale && duration > 0) {
        builder.setProgress(10000, (elapsed.coerceAtMost(duration) * 10000 / duration).toInt(), false)
      }
    }
    if (!stale) {
      val start = ((state.optLong("updatedAt") - state.optLong("offsetSeconds")) * 1000)
        .coerceAtMost(System.currentTimeMillis())
      builder.setWhen(start).setUsesChronometer(true)
      val actions = state.optJSONArray("actions")
      if (actions != null) for (index in 0 until actions.length()) {
        val action = actions.optString(index)
        if (action !in listOf("pause", "finish", "stop", "cancel")) continue
        val label = if (action == "finish" || action == "stop") "Done" else action.replaceFirstChar { it.uppercase() }
        val icon = when (action) {
          "pause" -> android.R.drawable.ic_media_pause
          "finish", "stop" -> android.R.drawable.checkbox_on_background
          else -> android.R.drawable.ic_menu_close_clear_cancel
        }
        builder.addAction(icon, label, broadcast(context, "action", session, action, state.optString("actionRef")))
      }
      val alarm = context.getSystemService(Context.ALARM_SERVICE) as AlarmManager
      alarm.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, staleAt * 1000, broadcast(context, "stale", session))
    }
    prefs.edit().putString("session", session).putString("state", state.toString()).apply()
    // Permission and channel settings are controlled by the OS.
    if (Build.VERSION.SDK_INT < 33 || context.checkSelfPermission("android.permission.POST_NOTIFICATIONS") ==
      android.content.pm.PackageManager.PERMISSION_GRANTED) {
      try { notifications.notify(notificationId, builder.build()) } catch (_: SecurityException) { }
    }
  }

  fun markStale(context: Context, session: String) {
    val prefs = SurfaceStore.prefs(context)
    if (prefs.getString("session", "") != session) return
    val state = try { JSONObject(prefs.getString("state", "{}") ?: "{}") } catch (_: Exception) { return }
    if (state.optLong("staleAt") <= System.currentTimeMillis() / 1000) apply(context, state)
  }
}

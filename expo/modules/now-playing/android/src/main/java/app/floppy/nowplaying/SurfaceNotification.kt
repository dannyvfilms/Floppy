package app.floppy.nowplaying

import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.graphics.BitmapFactory
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.PorterDuff
import android.graphics.PorterDuffXfermode
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.Shader
import android.graphics.drawable.Icon
import android.net.Uri
import android.os.Build
import android.os.SystemClock
import android.util.Base64
import android.util.TypedValue
import android.view.View
import android.widget.RemoteViews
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

  private fun clock(seconds: Long): String {
    val hours = seconds / 3600
    val minutes = (seconds % 3600) / 60
    return if (hours > 0) String.format(Locale.US, "%d:%02d:%02d", hours, minutes, seconds % 60)
      else String.format(Locale.US, "%d:%02d", minutes, seconds % 60)
  }

  // Blur a small copy before scaling it up so the extension has no hard detail.
  private fun blurredArtwork(image: Bitmap): Bitmap {
    val width = 32
    val height = 16
    val sample = Bitmap.createScaledBitmap(image, width, height, true)
    val pixels = IntArray(width * height)
    val buffer = IntArray(pixels.size)
    sample.getPixels(pixels, 0, width, 0, 0, width, height)
    repeat(3) {
      for (y in 0 until height) for (x in 0 until width) {
        var r = 0; var g = 0; var b = 0
        for (offset in -3..3) {
          val color = pixels[y * width + (x + offset).coerceIn(0, width - 1)]
          r += Color.red(color); g += Color.green(color); b += Color.blue(color)
        }
        buffer[y * width + x] = Color.rgb(r / 7, g / 7, b / 7)
      }
      for (y in 0 until height) for (x in 0 until width) {
        var r = 0; var g = 0; var b = 0
        for (offset in -3..3) {
          val color = buffer[(y + offset).coerceIn(0, height - 1) * width + x]
          r += Color.red(color); g += Color.green(color); b += Color.blue(color)
        }
        pixels[y * width + x] = Color.rgb(r / 7, g / 7, b / 7)
      }
    }
    return Bitmap.createBitmap(pixels, width, height, Bitmap.Config.ARGB_8888)
  }

  // Feather a 16:9 image into the soft extension behind the controls.
  private fun artworkBackdrop(image: Bitmap, widthDp: Float, capAtActions: Boolean, compact: Boolean = false): Bitmap {
    val height = if (compact) 144 else 400
    val width = (height * widthDp / if (compact) 48 else 140).toInt().coerceIn(572, 1000)
    val result = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
    val canvas = Canvas(result)
    val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
    val soft = blurredArtwork(image)
    canvas.drawBitmap(soft, null, Rect(0, 0, width, height), paint)
    val bottom = if (capAtActions) height * 104f / 140f else height.toFloat()
    val sharpWidth = minOf(width * 2 / 3f, bottom * 16 / 9)
    val sharpHeight = sharpWidth * 9 / 16
    val left = width - sharpWidth
    val top = if (capAtActions) bottom - sharpHeight else (bottom - sharpHeight) / 2
    val layer = canvas.saveLayer(0f, 0f, width.toFloat(), height.toFloat(), null)
    val targetRatio = 16f / 9f
    val imageRatio = image.width.toFloat() / image.height
    val cropWidth = if (imageRatio > targetRatio) (image.height * targetRatio).toInt() else image.width
    val cropHeight = if (imageRatio > targetRatio) image.height else (image.width / targetRatio).toInt()
    val x = (image.width - cropWidth) / 2
    val y = (image.height - cropHeight) / 2
    canvas.drawBitmap(image, Rect(x, y, x + cropWidth, y + cropHeight),
      RectF(left, top, width.toFloat(), top + sharpHeight), paint)
    paint.shader = LinearGradient(left, 0f, width.toFloat(), 0f,
      intArrayOf(0x00000000, 0x28000000, 0x80000000.toInt(), 0xd9000000.toInt(),
        0xff000000.toInt(), 0xff000000.toInt(), 0xb3000000.toInt(), 0x33000000, 0x00000000),
      floatArrayOf(0f, 0.10f, 0.20f, 0.30f, 0.40f, 0.75f, 0.85f, 0.93f, 1f), Shader.TileMode.CLAMP)
    paint.xfermode = PorterDuffXfermode(PorterDuff.Mode.DST_IN)
    canvas.drawRect(left, top, width.toFloat(), top + sharpHeight, paint)
    paint.shader = LinearGradient(0f, top, 0f, top + sharpHeight,
      intArrayOf(0x00000000, 0x38000000, 0xcc000000.toInt(), 0xff000000.toInt(),
        0xff000000.toInt(), 0xcc000000.toInt(), 0x38000000, 0x00000000),
      floatArrayOf(0f, 0.08f, 0.16f, 0.25f, 0.75f, 0.84f, 0.92f, 1f), Shader.TileMode.CLAMP)
    canvas.drawRect(left, top, width.toFloat(), top + sharpHeight, paint)
    canvas.restoreToCount(layer)
    paint.xfermode = null
    paint.shader = LinearGradient(0f, 0f, width.toFloat(), 0f,
      intArrayOf(0xd918181b.toInt(), 0x8018181b.toInt(), 0x1418181b),
      floatArrayOf(0f, 0.5f, 1f), Shader.TileMode.CLAMP)
    canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), paint)
    // Fade the entire backdrop into the system notification at its outer edges.
    val edgeColors = intArrayOf(0x00000000, 0x26000000, 0xbf000000.toInt(),
      0xff000000.toInt(), 0xff000000.toInt(), 0xbf000000.toInt(), 0x26000000, 0x00000000)
    val edgeStops = floatArrayOf(0f, 0.04f, 0.10f, 0.18f, 0.82f, 0.90f, 0.96f, 1f)
    paint.shader = LinearGradient(0f, 0f, width.toFloat(), 0f, edgeColors, edgeStops, Shader.TileMode.CLAMP)
    paint.xfermode = PorterDuffXfermode(PorterDuff.Mode.DST_IN)
    canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), paint)
    paint.shader = LinearGradient(0f, 0f, 0f, height.toFloat(), edgeColors, edgeStops, Shader.TileMode.CLAMP)
    canvas.drawRect(0f, 0f, width.toFloat(), height.toFloat(), paint)
    paint.shader = null
    paint.xfermode = null
    return result
  }

  private fun customViews(context: Context, state: JSONObject, artwork: android.graphics.Bitmap?, stale: Boolean): Pair<RemoteViews, RemoteViews> {
    val compact = RemoteViews(context.packageName, R.layout.now_playing_collapsed)
    val expanded = RemoteViews(context.packageName, R.layout.now_playing_expanded)
    val width = if (Build.VERSION.SDK_INT >= 31) {
      (context.resources.configuration.screenWidthDp - 96).coerceIn(200, 320).toFloat()
    } else 280f
    // System UI reserves trailing space for the collapsed notification's expand button.
    val compactWidth = (width - 44f).coerceAtLeast(156f)
    if (Build.VERSION.SDK_INT >= 31) {
      // Custom notification content is measured as wrap-content by System UI.
      compact.setViewLayoutWidth(R.id.now_playing_compact_root, compactWidth, TypedValue.COMPLEX_UNIT_DIP)
      expanded.setViewLayoutWidth(R.id.now_playing_expanded_root, width, TypedValue.COMPLEX_UNIT_DIP)
    }
    val duration = state.optLong("durationSeconds")
    val elapsed = (state.optLong("offsetSeconds") + System.currentTimeMillis() / 1000 - state.optLong("updatedAt")).coerceAtLeast(0)
    val base = SystemClock.elapsedRealtime() - elapsed * 1000
    val episode = state.optString("episode")
    val title = listOf(state.optString("title"), episode).filter { it.isNotEmpty() }.joinToString(" · ")
    compact.setTextViewText(R.id.now_playing_compact_title, title)
    expanded.setTextViewText(R.id.now_playing_title, title)
    if (artwork != null) {
      compact.setViewVisibility(R.id.now_playing_compact_artwork, View.VISIBLE)
      expanded.setViewVisibility(R.id.now_playing_artwork, View.VISIBLE)
      compact.setInt(R.id.now_playing_compact_root, "setBackgroundColor", Color.TRANSPARENT)
      compact.setImageViewBitmap(R.id.now_playing_compact_artwork, artworkBackdrop(artwork, compactWidth, false, compact = true))
      val capAtActions = !stale && (state.optJSONArray("actions")?.length() ?: 0) > 0
      expanded.setInt(R.id.now_playing_expanded_root, "setBackgroundColor", Color.TRANSPARENT)
      expanded.setImageViewBitmap(R.id.now_playing_artwork, artworkBackdrop(artwork, width, capAtActions))
    } else {
      compact.setViewVisibility(R.id.now_playing_compact_artwork, View.GONE)
      expanded.setViewVisibility(R.id.now_playing_artwork, View.GONE)
      compact.setInt(R.id.now_playing_compact_root, "setBackgroundColor", 0xff18181b.toInt())
      expanded.setInt(R.id.now_playing_expanded_root, "setBackgroundColor", 0xff18181b.toInt())
    }
    val format = if (duration > 0 && !stale) "%s\u2009/\u2009${clock(duration)}" else null
    compact.setChronometer(R.id.now_playing_compact_time, base, format, !stale)
    expanded.setChronometer(R.id.now_playing_time, base, format, !stale)
    if (stale) {
      compact.setTextViewText(R.id.now_playing_compact_time, "Stale")
      expanded.setTextViewText(R.id.now_playing_time, "Stale")
    }
    expanded.setViewVisibility(R.id.now_playing_progress, if (duration > 0 && !stale) View.VISIBLE else View.GONE)
    expanded.setViewVisibility(R.id.now_playing_divider, if (duration > 0 && !stale) View.GONE else View.VISIBLE)
    if (duration > 0 && !stale) {
      expanded.setProgressBar(R.id.now_playing_progress, 10000, (elapsed.coerceAtMost(duration) * 10000 / duration).toInt(), false)
    }
    val actions = state.optJSONArray("actions")
    expanded.setViewVisibility(R.id.now_playing_actions, if (!stale && (actions?.length() ?: 0) > 0) View.VISIBLE else View.GONE)
    val available = (0 until (actions?.length() ?: 0)).mapNotNull { actions?.optString(it) }
    expanded.setViewVisibility(R.id.now_playing_action_spacer,
      if ("cancel" in available && "pause" !in available) View.VISIBLE else View.GONE)
    for ((id, choices) in listOf(
      R.id.now_playing_cancel to listOf("cancel"),
      R.id.now_playing_pause to listOf("pause"),
      R.id.now_playing_done to listOf("finish", "stop")
    )) {
      val action = available.firstOrNull { it in choices } ?: ""
      if (stale || action.isEmpty()) {
        expanded.setViewVisibility(id, View.GONE)
        continue
      }
      val label = if (action == "finish" || action == "stop") "Done" else action.replaceFirstChar { it.uppercase() }
      expanded.setTextViewText(id, label)
      val background = when (action) {
        "pause" -> R.drawable.now_playing_action_bg
        "cancel" -> R.drawable.now_playing_cancel_bg
        else -> R.drawable.now_playing_stop_bg
      }
      val color = when (action) {
        "pause" -> 0xffa5b4fc.toInt()
        "cancel" -> 0xfffca5a5.toInt()
        else -> 0xff86efac.toInt()
      }
      expanded.setInt(id, "setBackgroundResource", background)
      expanded.setTextColor(id, color)
      expanded.setContentDescription(id, label)
      expanded.setOnClickPendingIntent(id, broadcast(context, "action", state.optString("sessionId"), action, state.optString("actionRef")))
    }
    return compact to expanded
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
    val builder = if (Build.VERSION.SDK_INT >= 26) Notification.Builder(context, channel) else Notification.Builder(context)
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
    builder.setSmallIcon(android.R.drawable.ic_media_play)
      .setContentTitle(state.optString("title"))
      .setContentText(detail)
      .setContentIntent(open)
      .setDeleteIntent(broadcast(context, "dismiss", session))
      .setOngoing(true).setOnlyAlertOnce(true)
      .setShowWhen(false)
    if (Build.VERSION.SDK_INT >= 24) {
      val (compact, expanded) = customViews(context, state, artwork, stale)
      builder.setStyle(Notification.DecoratedCustomViewStyle()).setCustomContentView(compact).setCustomBigContentView(expanded)
    } else {
      if (artwork != null) builder.setLargeIcon(artwork)
      builder.setStyle(if (artwork != null) Notification.BigPictureStyle().bigPicture(artwork).setSummaryText(detail)
        else Notification.BigTextStyle().bigText(detail)).setShowWhen(!stale)
    }
    if (!stale) {
      val start = (state.optLong("updatedAt") - state.optLong("offsetSeconds")) * 1000
      if (Build.VERSION.SDK_INT < 24) builder.setWhen(start).setUsesChronometer(true)
      val actions = state.optJSONArray("actions")
      if (Build.VERSION.SDK_INT < 24 && actions != null) for (index in 0 until actions.length()) {
        val action = actions.optString(index)
        if (action in listOf("pause", "finish", "stop", "cancel")) {
          val icon = when (action) {
            "pause" -> android.R.drawable.ic_media_pause
            "stop" -> android.R.drawable.ic_menu_close_clear_cancel
            "finish" -> android.R.drawable.checkbox_on_background
            else -> android.R.drawable.ic_menu_close_clear_cancel
          }
          builder.addAction(Notification.Action.Builder(Icon.createWithResource(context, icon), action.replaceFirstChar { it.uppercase() },
            broadcast(context, "action", session, action, state.optString("actionRef"))).build())
        }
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

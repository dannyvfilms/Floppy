package app.floppy.nowplaying

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.io.ByteArrayOutputStream
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

// Credentials are encrypted with an installation-local Android Keystore key.
internal object SurfaceStore {
  private const val alias = "floppy.now-playing"
  fun prefs(context: Context) = context.getSharedPreferences("floppy.now-playing", Context.MODE_PRIVATE)

  @Synchronized private fun key(): SecretKey {
    val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
    (store.getKey(alias, null) as? SecretKey)?.let { return it }
    return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").apply {
      init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
        .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
        .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
    }.generateKey()
  }

  fun save(context: Context, config: JSONObject) {
    val cipher = Cipher.getInstance("AES/GCM/NoPadding")
    cipher.init(Cipher.ENCRYPT_MODE, key())
    val bytes = cipher.iv + cipher.doFinal(config.toString().toByteArray(Charsets.UTF_8))
    prefs(context).edit().putString("config", Base64.encodeToString(bytes, Base64.NO_WRAP)).apply()
  }

  fun load(context: Context): JSONObject? = try {
    val encoded = prefs(context).getString("config", null)
    if (encoded == null) null else {
      val bytes = Base64.decode(encoded, Base64.NO_WRAP)
      val cipher = Cipher.getInstance("AES/GCM/NoPadding")
      cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, bytes.copyOfRange(0, 12)))
      JSONObject(String(cipher.doFinal(bytes.copyOfRange(12, bytes.size)), Charsets.UTF_8))
    }
  } catch (_: Exception) { null }

  fun clear(context: Context) {
    prefs(context).edit().clear().commit()
    SurfaceNotification.remove(context)
  }

  fun request(config: JSONObject, method: String, suffix: String = "", body: JSONObject? = null): JSONObject? {
    val bytes = requestBytes(config, method, suffix, body, 65536) ?: return null
    return try { if (bytes.isEmpty()) JSONObject() else JSONObject(String(bytes, Charsets.UTF_8)) }
      catch (_: Exception) { null }
  }

  fun artwork(config: JSONObject, session: String, key: String): ByteArray? {
    if (!session.matches(Regex("[0-9a-f]{64}")) || !key.matches(Regex("[0-9a-f]{64}"))) return null
    val bytes = requestBytes(config, "GET", "artwork/?session=$session&key=$key&variant=display", null, 160 * 1024) ?: return null
    return bytes.takeIf { it.size >= 2 && it[0] == 0xff.toByte() && it[1] == 0xd8.toByte() }
  }

  private fun requestBytes(config: JSONObject, method: String, suffix: String, body: JSONObject?, limit: Int): ByteArray? {
    var connection: HttpURLConnection? = null
    return try {
      val base = config.getString("serverUrl").trimEnd('/')
      val url = URL("$base/api/v1/playback/surfaces/devices/${config.getString("deviceId")}/$suffix")
      if (url.protocol != "https" && url.protocol != "http") return null
      connection = (url.openConnection() as HttpURLConnection).apply {
        requestMethod = method
        connectTimeout = 8000
        readTimeout = 8000
        instanceFollowRedirects = false
        setRequestProperty("Authorization", "PlaybackSurface ${config.getString("credential")}")
        if (body != null) {
          doOutput = true
          setRequestProperty("Content-Type", "application/json")
          outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
        }
      }
      if (connection.responseCode !in 200..299) null
      else if (connection.responseCode == 204) ByteArray(0)
      else connection.inputStream.use { input ->
        val output = ByteArrayOutputStream()
        val buffer = ByteArray(4096)
        while (true) {
          val count = input.read(buffer)
          if (count < 0) break
          if (output.size() + count > limit) return null
          output.write(buffer, 0, count)
        }
        output.toByteArray()
      }
    } catch (_: Exception) { null } finally { connection?.disconnect() }
  }

  fun report(context: Context, body: JSONObject) {
    val config = load(context) ?: return
    request(config, "POST", body = body)
  }
}

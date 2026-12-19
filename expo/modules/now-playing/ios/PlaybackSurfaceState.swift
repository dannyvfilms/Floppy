import ActivityKit
import Foundation
import Security

struct PlaybackSurfaceAttributes: ActivityAttributes {
  struct ContentState: Codable, Hashable {
    var sessionId: String
    var title: String
    var episode: String
    var offsetSeconds: Int
    var durationSeconds: Int
    var updatedAt: Int
    var staleAt: Int
    var actions: [String]
    var actionRef: String
    var source: String
    var mediaType: String
    var mediaId: String
    var href: String
    var artworkKey: String?
    var artwork: String?
    var artworkRevision: Int?

    var start: Date { Date(timeIntervalSince1970: TimeInterval(updatedAt - offsetSeconds)) }
  }
  var deviceId: String
}

struct SurfaceConfiguration: Codable {
  var accountKey: String
  var deviceId: String
  var credential: String
  var serverUrl: String
  var pushEnabled: Bool
}

private final class SurfaceRedirectGuard: NSObject, URLSessionTaskDelegate {
  func urlSession(_ session: URLSession, task: URLSessionTask,
                  willPerformHTTPRedirection response: HTTPURLResponse,
                  newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
    completionHandler(nil)
  }
}

// The widget sees only the active installation ID. Credentials remain in the app keychain.
enum SurfaceStore {
  private static let service = "app.floppy.now-playing"
  private static let account = "device"
  private static let session = URLSession(configuration: .ephemeral, delegate: SurfaceRedirectGuard(), delegateQueue: nil)
  static var shared: UserDefaults? {
    guard let group = Bundle.main.object(forInfoDictionaryKey: "FLOPPY_APP_GROUP") as? String else { return nil }
    return UserDefaults(suiteName: group)
  }

  private static var artworkDirectory: URL? {
    guard let group = Bundle.main.object(forInfoDictionaryKey: "FLOPPY_APP_GROUP") as? String else { return nil }
    return FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: group)?
      .appendingPathComponent("NowPlayingArtwork", isDirectory: true)
  }

  private static func artworkFile(_ key: String) -> URL? {
    guard key.range(of: "^[0-9a-f]{64}$", options: .regularExpression) != nil else { return nil }
    return artworkDirectory?.appendingPathComponent(key + ".jpg")
  }

  static func displayArtwork(_ key: String) -> Data? {
    guard let file = artworkFile(key) else { return nil }
    return try? Data(contentsOf: file)
  }

  static func cacheDisplayArtwork(_ config: SurfaceConfiguration, state: PlaybackSurfaceAttributes.ContentState) async -> Bool {
    guard let key = state.artworkKey, let file = artworkFile(key),
          !FileManager.default.fileExists(atPath: file.path),
          let data = await request(config, method: "GET", suffix: "artwork/?session=\(state.sessionId)&key=\(key)&variant=display"),
          data.count <= 160 * 1024, data.starts(with: [0xff, 0xd8]), current(config.deviceId) else { return false }
    do {
      try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
      try data.write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
      if !current(config.deviceId) {
        try? FileManager.default.removeItem(at: file)
        return false
      }
      return true
    } catch { return false }
  }

  static func load() -> SurfaceConfiguration? {
    let query: [String: Any] = [
      kSecClass as String: kSecClassGenericPassword,
      kSecAttrService as String: service, kSecAttrAccount as String: account,
      kSecReturnData as String: true, kSecMatchLimit as String: kSecMatchLimitOne
    ]
    var result: CFTypeRef?
    guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
          let data = result as? Data else { return nil }
    return try? JSONDecoder().decode(SurfaceConfiguration.self, from: data)
  }

  static func save(_ config: SurfaceConfiguration) {
    guard let data = try? JSONEncoder().encode(config) else { return }
    let query: [String: Any] = [
      kSecClass as String: kSecClassGenericPassword,
      kSecAttrService as String: service, kSecAttrAccount as String: account
    ]
    SecItemDelete(query as CFDictionary)
    var item = query
    item[kSecValueData as String] = data
    item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
    if SecItemAdd(item as CFDictionary, nil) == errSecSuccess {
      shared?.set(config.deviceId, forKey: "deviceId")
    }
  }

  static func clear() {
    shared?.removeObject(forKey: "deviceId")
    shared?.removeObject(forKey: "dismissed")
    if let directory = artworkDirectory { try? FileManager.default.removeItem(at: directory) }
    SecItemDelete([
      kSecClass as String: kSecClassGenericPassword,
      kSecAttrService as String: service, kSecAttrAccount as String: account
    ] as CFDictionary)
  }

  static func current(_ id: String) -> Bool { shared?.string(forKey: "deviceId") == id }

  static func visible(_ id: String, session: String) -> Bool {
    current(id) && shared?.string(forKey: "dismissed") != session
  }

  static func withArtwork(_ config: SurfaceConfiguration, state: PlaybackSurfaceAttributes.ContentState)
    async -> PlaybackSurfaceAttributes.ContentState {
    guard state.artwork == nil, let key = state.artworkKey, !key.isEmpty,
          let data = await request(config, method: "GET", suffix: "artwork/?session=\(state.sessionId)&key=\(key)"),
          data.count <= 2100, data.starts(with: [0xff, 0xd8]) else { return state }
    var result = state
    result.artwork = data.base64EncodedString()
    return result
  }

  static func request(_ config: SurfaceConfiguration, method: String, suffix: String = "",
                      body: [String: Any]? = nil) async -> Data? {
    guard let url = URL(string: config.serverUrl.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
                        + "/api/v1/playback/surfaces/devices/" + config.deviceId + "/" + suffix),
          ["https", "http"].contains(url.scheme?.lowercased() ?? "") else { return nil }
    var request = URLRequest(url: url, timeoutInterval: 10)
    request.httpMethod = method
    request.setValue("PlaybackSurface " + config.credential, forHTTPHeaderField: "Authorization")
    if let body {
      request.setValue("application/json", forHTTPHeaderField: "Content-Type")
      request.httpBody = try? JSONSerialization.data(withJSONObject: body)
    }
    guard let (data, response) = try? await session.data(for: request),
          let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode) else { return nil }
    return data
  }
}

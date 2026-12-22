import ActivityKit
import Foundation
import Security

extension Notification.Name {
  static let floppyCheckInChanged = Notification.Name("app.floppy.checkin.changed")
}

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
  var allowsPush: Bool?
}

private final class SurfaceRedirectGuard: NSObject, URLSessionTaskDelegate {
  func urlSession(_ session: URLSession, task: URLSessionTask,
                  willPerformHTTPRedirection response: HTTPURLResponse,
                  newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
    completionHandler(nil)
  }
}

// The widget sees only the active installation ID when an App Group is available.
// Credentials always remain in the app keychain.
enum SurfaceStore {
  private static let service = "app.floppy.now-playing"
  private static let account = "device"
  private static let session = URLSession(configuration: .ephemeral, delegate: SurfaceRedirectGuard(), delegateQueue: nil)
  private static var appGroup: String? {
    guard let group = Bundle.main.object(forInfoDictionaryKey: "FLOPPY_APP_GROUP") as? String,
          !group.isEmpty else { return nil }
    return group
  }

  static var shared: UserDefaults? { appGroup.flatMap { UserDefaults(suiteName: $0) } }
  static var local: UserDefaults { shared ?? .standard }
  static var pushAllowed: Bool {
    Bundle.main.object(forInfoDictionaryKey: "FLOPPY_SURFACE_PUSH") as? String == "YES"
  }

  private static var artworkDirectory: URL? {
    guard let group = appGroup else { return nil }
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

  static func save(_ config: SurfaceConfiguration) throws {
    let data = try JSONEncoder().encode(config)
    let query: [String: Any] = [
      kSecClass as String: kSecClassGenericPassword,
      kSecAttrService as String: service, kSecAttrAccount as String: account
    ]
    let changes = [kSecValueData as String: data]
    var status = SecItemUpdate(query as CFDictionary, changes as CFDictionary)
    if status == errSecItemNotFound {
      var item = query
      item[kSecValueData as String] = data
      item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
      status = SecItemAdd(item as CFDictionary, nil)
    }
    guard status == errSecSuccess else { throw NSError(domain: NSOSStatusErrorDomain, code: Int(status)) }
    if local.string(forKey: "deviceId") != config.deviceId {
      local.removeObject(forKey: "dismissed")
      local.removeObject(forKey: "lastStartedSession")
    }
    local.set(config.deviceId, forKey: "deviceId")
    local.removeObject(forKey: "pendingDeviceId")
  }

  static func invalidate(_ id: String) {
    guard current(id) else { return }
    local.removeObject(forKey: "deviceId")
    local.removeObject(forKey: "dismissed")
    local.removeObject(forKey: "lastStartedSession")
    if let directory = artworkDirectory { try? FileManager.default.removeItem(at: directory) }
  }

  static func deleteCredential(_ id: String) {
    guard load()?.deviceId == id else { return }
    SecItemDelete([
      kSecClass as String: kSecClassGenericPassword,
      kSecAttrService as String: service, kSecAttrAccount as String: account
    ] as CFDictionary)
  }

  static func current(_ id: String) -> Bool { local.string(forKey: "deviceId") == id }

  static func prepareActivityBuild() {
    // Installing an updated app removes its activities while preserving defaults.
    // Keep explicit dismissals, but discard the previous binary's start marker.
    guard let executable = Bundle.main.executableURL,
          let attributes = try? FileManager.default.attributesOfItem(atPath: executable.path),
          let modified = attributes[.modificationDate] as? Date else { return }
    let build = String(modified.timeIntervalSince1970)
    if local.string(forKey: "activityBuild") != build {
      local.removeObject(forKey: "lastStartedSession")
      local.set(build, forKey: "activityBuild")
    }
  }

  static func visible(_ id: String, session: String) -> Bool {
    // Without an App Group the extension cannot read host defaults. The host
    // ends the activity before sign-out or account replacement completes.
    guard appGroup != nil else { return true }
    return shared?.string(forKey: "deviceId") == id && shared?.string(forKey: "dismissed") != session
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

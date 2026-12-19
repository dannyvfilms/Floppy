import ActivityKit
import ExpoModulesCore
import Foundation

public final class NowPlayingSurfaceSubscriber: ExpoAppDelegateSubscriber {
  public func application(_ application: UIApplication,
                          didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
    SurfaceRuntime.shared.observe()
    return true
  }
}

final class SurfaceRuntime {
  static let shared = SurfaceRuntime()
  private let lock = NSLock()
  private var observing = false
  private var startToken = ""
  private var tokens: [String: String] = [:]
  private var observed = Set<String>()

  func observe() {
    let shouldObserve = lock.withLock {
      guard !observing else { return false }
      observing = true
      return true
    }
    guard shouldObserve else { return }
    if #available(iOS 17.2, *) {
      Task {
        for await token in Activity<PlaybackSurfaceAttributes>.pushToStartTokenUpdates {
          let value = token.map { String(format: "%02x", $0) }.joined()
          lock.withLock { startToken = value }
          if let config = SurfaceStore.load() {
            _ = await SurfaceStore.request(config, method: "PATCH", body: ["startToken": value])
          }
        }
      }
    }
    Task {
      for activity in Activity<PlaybackSurfaceAttributes>.activities { watch(activity) }
      for await activity in Activity<PlaybackSurfaceAttributes>.activityUpdates { watch(activity) }
    }
  }

  private func watch(_ activity: Activity<PlaybackSurfaceAttributes>) {
    guard lock.withLock({ observed.insert(activity.id).inserted }) else { return }
    guard SurfaceStore.current(activity.attributes.deviceId),
          SurfaceStore.shared?.string(forKey: "dismissed") != activity.content.state.sessionId else {
      Task { await activity.end(nil, dismissalPolicy: .immediate) }
      return
    }
    Task {
      // A push-to-start wakes the app so it can download the display artwork.
      await enrich(activity)
      for await _ in activity.contentUpdates {
        await enrich(activity)
      }
    }
    Task {
      for await token in activity.pushTokenUpdates {
        let value = token.map { String(format: "%02x", $0) }.joined()
        lock.withLock { tokens[activity.id] = value }
        await report(activity)
      }
    }
    Task {
      for await state in activity.activityStateUpdates {
        if state == .dismissed || state == .ended {
          if let config = SurfaceStore.load(), config.deviceId == activity.attributes.deviceId {
            var body: [String: Any] = ["endedActivityId": activity.id]
            if state == .dismissed {
              let session = activity.content.state.sessionId
              SurfaceStore.shared?.set(session, forKey: "dismissed")
              body["dismissedSession"] = session
            }
            _ = await SurfaceStore.request(config, method: "PATCH", body: body)
          }
          _ = lock.withLock { tokens.removeValue(forKey: activity.id) }
          return
        }
      }
    }
  }

  private func report(_ activity: Activity<PlaybackSurfaceAttributes>) async {
    guard let config = SurfaceStore.load(), config.deviceId == activity.attributes.deviceId,
          let token = lock.withLock({ tokens[activity.id] }) else { return }
    _ = await SurfaceStore.request(config, method: "PATCH", body: [
      "activityId": activity.id, "activityToken": token
    ])
  }

  private func enrich(_ activity: Activity<PlaybackSurfaceAttributes>) async {
    guard let config = SurfaceStore.load(), config.deviceId == activity.attributes.deviceId else { return }
    let state = activity.content.state
    let cached = await SurfaceStore.cacheDisplayArtwork(config, state: state)
    let enriched = await SurfaceStore.withArtwork(config, state: state)
    guard cached || enriched.artwork != state.artwork, SurfaceStore.current(config.deviceId),
          activity.content.state.sessionId == state.sessionId,
          activity.content.state.artworkKey == state.artworkKey else { return }
    var latest = activity.content.state
    latest.artwork = enriched.artwork
    if cached { latest.artworkRevision = 1 }
    await activity.update(ActivityContent(state: latest, staleDate: Date(timeIntervalSince1970: TimeInterval(latest.staleAt))))
  }

  func configured() async {
    let token = lock.withLock { startToken }
    if let config = SurfaceStore.load(), !token.isEmpty {
      _ = await SurfaceStore.request(config, method: "PATCH", body: ["startToken": token])
    }
    for activity in Activity<PlaybackSurfaceAttributes>.activities { await report(activity) }
  }

  func prepare(_ accountKey: String) -> [String: Any] {
    if let config = SurfaceStore.load(), config.accountKey != accountKey { clear() }
    let id = SurfaceStore.load()?.deviceId ?? UUID().uuidString
    var remoteStart = false
    if #available(iOS 17.2, *) { remoteStart = true }
    return ["deviceId": id, "osMajor": ProcessInfo.processInfo.operatingSystemVersion.majorVersion,
            "remoteStart": remoteStart, "startToken": lock.withLock { startToken }]
  }

  func clear() {
    let previous = SurfaceStore.load()
    SurfaceStore.clear()
    Task {
      for activity in Activity<PlaybackSurfaceAttributes>.activities {
        await activity.end(nil, dismissalPolicy: .immediate)
      }
      if let previous { _ = await SurfaceStore.request(previous, method: "DELETE") }
    }
  }

  func sync(_ json: String, localStart: Bool) async {
    guard let config = SurfaceStore.load() else { return }
    let existing = Activity<PlaybackSurfaceAttributes>.activities.filter { $0.attributes.deviceId == config.deviceId }
    guard let data = json.data(using: .utf8),
          var state = try? JSONDecoder().decode(PlaybackSurfaceAttributes.ContentState.self, from: data) else {
      for activity in existing { await activity.end(nil, dismissalPolicy: .immediate) }
      return
    }
    guard SurfaceStore.shared?.string(forKey: "dismissed") != state.sessionId,
          state.staleAt > Int(Date().timeIntervalSince1970) else { return }
    if let previous = existing.first?.content.state, previous.artworkKey == state.artworkKey {
      state.artwork = previous.artwork
    }
    let content = ActivityContent(state: state, staleDate: Date(timeIntervalSince1970: TimeInterval(state.staleAt)))
    if let activity = existing.first {
      if localStart { await activity.update(content) }
    } else if localStart && ActivityAuthorizationInfo().areActivitiesEnabled {
      if let activity = try? Activity.request(attributes: PlaybackSurfaceAttributes(deviceId: config.deviceId),
                                               content: content, pushType: config.pushEnabled ? .token : nil) {
        watch(activity)
      }
    }
    guard let activity = Activity<PlaybackSurfaceAttributes>.activities.first(where: {
      $0.attributes.deviceId == config.deviceId && $0.content.state.sessionId == state.sessionId
    }) else { return }
    await enrich(activity)
  }
}

public final class NowPlayingSurfaceModule: Module {
  public func definition() -> ModuleDefinition {
    Name("NowPlayingSurface")
    OnCreate { SurfaceRuntime.shared.observe() }
    Function("createAccountNonce") { UUID().uuidString }
    Function("prepare") { (accountKey: String) -> [String: Any] in
      SurfaceRuntime.shared.prepare(accountKey)
    }
    AsyncFunction("configure") { (json: String) async throws in
      let config = try JSONDecoder().decode(SurfaceConfiguration.self, from: Data(json.utf8))
      SurfaceStore.save(config)
      await SurfaceRuntime.shared.configured()
    }
    AsyncFunction("sync") { (json: String, localStart: Bool) async in
      await SurfaceRuntime.shared.sync(json, localStart: localStart)
    }
    AsyncFunction("state") { () async -> String in
      guard let config = SurfaceStore.load(),
            let data = await SurfaceStore.request(config, method: "GET") else { return "{}" }
      return String(data: data, encoding: .utf8) ?? "{}"
    }
    Function("clear") { SurfaceRuntime.shared.clear() }
  }
}

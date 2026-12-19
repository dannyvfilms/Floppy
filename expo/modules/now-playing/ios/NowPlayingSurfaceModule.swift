import ActivityKit
import ExpoModulesCore
import Foundation
import OSLog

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
  private let log = Logger(subsystem: "app.floppy.now-playing", category: "runtime")
  private var observing = false
  private var startToken = ""
  private var tokens: [String: String] = [:]
  private var observed = Set<String>()
  private var lastStatus = ""

  func status(_ message: String) {
    let changed = lock.withLock {
      guard lastStatus != message else { return false }
      lastStatus = message
      return true
    }
    if changed { log.notice("\(message, privacy: .public)") }
  }

  func observe() {
    let shouldObserve = lock.withLock {
      guard !observing else { return false }
      observing = true
      return true
    }
    guard shouldObserve else { return }
    if SurfaceStore.pushAllowed, #available(iOS 17.2, *) {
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
          SurfaceStore.local.string(forKey: "dismissed") != activity.content.state.sessionId else {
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
    if SurfaceStore.pushAllowed {
      Task {
        for await token in activity.pushTokenUpdates {
          let value = token.map { String(format: "%02x", $0) }.joined()
          lock.withLock { tokens[activity.id] = value }
          await report(activity)
        }
      }
    }
    Task {
      for await state in activity.activityStateUpdates {
        log.notice("ActivityKit state: \(String(describing: state), privacy: .public)")
        if state == .dismissed || state == .ended {
          if let config = SurfaceStore.load(), config.deviceId == activity.attributes.deviceId {
            var body: [String: Any] = ["endedActivityId": activity.id]
            if state == .dismissed {
              let session = activity.content.state.sessionId
              SurfaceStore.local.set(session, forKey: "dismissed")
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
    guard SurfaceStore.pushAllowed, let config = SurfaceStore.load(),
          SurfaceStore.current(config.deviceId), config.deviceId == activity.attributes.deviceId,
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
    guard SurfaceStore.pushAllowed else { return }
    let token = lock.withLock { startToken }
    if let config = SurfaceStore.load(), !token.isEmpty {
      _ = await SurfaceStore.request(config, method: "PATCH", body: ["startToken": token])
    }
    for activity in Activity<PlaybackSurfaceAttributes>.activities { await report(activity) }
  }

  func prepare(_ accountKey: String) async -> [String: Any] {
    SurfaceStore.prepareActivityBuild()
    if let config = SurfaceStore.load(), config.accountKey != accountKey ||
        config.allowsPush != SurfaceStore.pushAllowed || !SurfaceStore.current(config.deviceId) {
      await clear()
    }
    let id = SurfaceStore.load()?.deviceId ?? UUID().uuidString.lowercased()
    SurfaceStore.local.set(id, forKey: "pendingDeviceId")
    var remoteStart = false
    if SurfaceStore.pushAllowed, #available(iOS 17.2, *) { remoteStart = true }
    return ["deviceId": id, "osMajor": ProcessInfo.processInfo.operatingSystemVersion.majorVersion,
            "remoteStart": remoteStart, "startToken": SurfaceStore.pushAllowed ? lock.withLock { startToken } : ""]
  }

  func clear() async {
    SurfaceStore.local.removeObject(forKey: "pendingDeviceId")
    let previous = SurfaceStore.load()
    if let previous {
      // Hide the old account immediately, then finish ending its activities before
      // allowing sign-out or an account replacement to complete.
      SurfaceStore.invalidate(previous.deviceId)
      for activity in Activity<PlaybackSurfaceAttributes>.activities where activity.attributes.deviceId == previous.deviceId {
        await activity.end(nil, dismissalPolicy: .immediate)
      }
      SurfaceStore.deleteCredential(previous.deviceId)
      _ = await SurfaceStore.request(previous, method: "DELETE")
    }
  }

  func sync(_ json: String, localStart: Bool) async {
    guard let config = SurfaceStore.load(), SurfaceStore.current(config.deviceId) else {
      status("No active surface registration")
      return
    }
    let existing = Activity<PlaybackSurfaceAttributes>.activities.filter { $0.attributes.deviceId == config.deviceId }
    guard let data = json.data(using: .utf8),
          var state = try? JSONDecoder().decode(PlaybackSurfaceAttributes.ContentState.self, from: data) else {
      status(json == "null" ? "No playing session" : "Invalid playback state")
      for activity in existing { await activity.end(nil, dismissalPolicy: .immediate) }
      SurfaceStore.local.removeObject(forKey: "lastStartedSession")
      return
    }
    guard SurfaceStore.local.string(forKey: "dismissed") != state.sessionId else {
      status("Playing session was dismissed")
      return
    }
    guard state.staleAt > Int(Date().timeIntervalSince1970) else {
      status("Playing session is stale")
      return
    }
    if let previous = existing.first?.content.state, previous.artworkKey == state.artworkKey {
      state.artwork = previous.artwork
    }
    let content = ActivityContent(state: state, staleDate: Date(timeIntervalSince1970: TimeInterval(state.staleAt)))
    if let activity = existing.first {
      if localStart {
        await activity.update(content)
        SurfaceStore.local.set(state.sessionId, forKey: "lastStartedSession")
      }
      status("Live Activity active")
    } else if localStart && !ActivityAuthorizationInfo().areActivitiesEnabled {
      status("Live Activities are disabled by the system")
    } else if localStart && ActivityAuthorizationInfo().areActivitiesEnabled &&
                SurfaceStore.local.string(forKey: "lastStartedSession") != state.sessionId && SurfaceStore.current(config.deviceId) {
      do {
        let activity = try Activity.request(attributes: PlaybackSurfaceAttributes(deviceId: config.deviceId),
                                            content: content, pushType: SurfaceStore.pushAllowed && config.pushEnabled ? .token : nil)
        SurfaceStore.local.set(state.sessionId, forKey: "lastStartedSession")
        watch(activity)
        status("Live Activity requested (state \(String(describing: activity.activityState)))")
      } catch {
        let failure = String(describing: type(of: error))
        log.error("Could not start Live Activity: \(failure, privacy: .public)")
        status("Live Activity start failed (code \((error as NSError).code))")
      }
    } else if localStart {
      status("Previously started activity is no longer visible")
    } else {
      status("Waiting for remote activity")
    }
    guard let activity = Activity<PlaybackSurfaceAttributes>.activities.first(where: {
      $0.attributes.deviceId == config.deviceId && $0.content.state.sessionId == state.sessionId
    }) else { return }
    // Artwork can take several seconds. The activity is already available to iOS.
    Task { await enrich(activity) }
  }
}

public final class NowPlayingSurfaceModule: Module {
  private var checkInObserver: NSObjectProtocol?

  public func definition() -> ModuleDefinition {
    Name("NowPlayingSurface")
    Events("onCheckInChanged")
    OnStartObserving("onCheckInChanged") { [weak self] in
      self?.checkInObserver = NotificationCenter.default.addObserver(
        forName: Notification.Name.floppyCheckInChanged, object: nil, queue: .main
      ) { [weak self] _ in self?.sendEvent("onCheckInChanged") }
    }
    OnStopObserving("onCheckInChanged") { [weak self] in
      if let observer = self?.checkInObserver { NotificationCenter.default.removeObserver(observer) }
      self?.checkInObserver = nil
    }
    OnCreate { SurfaceRuntime.shared.observe() }
    Function("createAccountNonce") { UUID().uuidString }
    Function("reportFailure") { (step: String, status: Int) in
      let allowed = ["prepare", "register", "configure", "refresh", "sync"]
      SurfaceRuntime.shared.status("\(allowed.contains(step) ? step : "surface") failed (status \(status))")
    }
    AsyncFunction("prepare") { (accountKey: String) async -> [String: Any] in
      await SurfaceRuntime.shared.prepare(accountKey)
    }
    AsyncFunction("configure") { (json: String) async throws in
      var config = try JSONDecoder().decode(SurfaceConfiguration.self, from: Data(json.utf8))
      // UUIDs are returned in lowercase by the server, including IDs created by older builds.
      guard let pending = SurfaceStore.local.string(forKey: "pendingDeviceId"),
            let pendingID = UUID(uuidString: pending), let deviceID = UUID(uuidString: config.deviceId),
            pendingID == deviceID else {
        throw NSError(domain: "NowPlayingSurface", code: 1)
      }
      config.allowsPush = SurfaceStore.pushAllowed
      config.pushEnabled = config.pushEnabled && SurfaceStore.pushAllowed
      try SurfaceStore.save(config)
      SurfaceRuntime.shared.status("Surface registered")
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
    AsyncFunction("clear") { () async in await SurfaceRuntime.shared.clear() }
  }
}

import AppIntents
import ActivityKit
import Foundation
import OSLog

@available(iOS 17.0, *)
struct PlaybackSurfaceIntent: LiveActivityIntent {
  static var title: LocalizedStringResource = "Update check-in"
  static var openAppWhenRun = false
  static var authenticationPolicy: IntentAuthenticationPolicy = .alwaysAllowed

  @Parameter(title: "Action") var action: String
  @Parameter(title: "Check-in reference") var actionRef: String
  @Parameter(title: "Device") var deviceId: String

  init() {}
  init(action: String, actionRef: String, deviceId: String) {
    self.action = action
    self.actionRef = actionRef
    self.deviceId = deviceId
  }

  func perform() async throws -> some IntentResult {
    let log = Logger(subsystem: "app.floppy.now-playing", category: "intent")
    log.notice("Check-in intent invoked")
    if let config = SurfaceStore.load(), config.deviceId == deviceId, SurfaceStore.current(deviceId) {
      if let data = await SurfaceStore.request(config, method: "POST", suffix: "actions/",
                                                body: ["action": action, "actionRef": actionRef]),
         SurfaceStore.current(deviceId) {
        let response = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        let stateData = (response?["state"] as? [String: Any]).flatMap { try? JSONSerialization.data(withJSONObject: $0) }
        var state = stateData.flatMap { try? JSONDecoder().decode(PlaybackSurfaceAttributes.ContentState.self, from: $0) }
        if let current = state { state = await SurfaceStore.withArtwork(config, state: current) }
        guard SurfaceStore.current(deviceId) else { return .result() }
        for activity in Activity<PlaybackSurfaceAttributes>.activities where activity.attributes.deviceId == deviceId {
          if let state {
            let content = ActivityContent(state: state, staleDate: Date(timeIntervalSince1970: TimeInterval(state.staleAt)))
            await activity.update(content)
          } else {
            await activity.end(nil, dismissalPolicy: .immediate)
          }
        }
        NotificationCenter.default.post(name: .floppyCheckInChanged, object: nil)
      } else {
        log.error("Check-in request failed")
      }
    } else {
      log.error("Check-in registration is unavailable")
    }
    return .result()
  }
}

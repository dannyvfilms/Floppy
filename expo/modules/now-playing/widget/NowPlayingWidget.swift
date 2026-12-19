import ActivityKit
import SwiftUI
import UIKit
import WidgetKit

@main
struct NowPlayingWidgetBundle: WidgetBundle {
  var body: some Widget { NowPlayingWidget() }
}

struct NowPlayingWidget: Widget {
  var body: some WidgetConfiguration {
    ActivityConfiguration(for: PlaybackSurfaceAttributes.self) { context in
      if SurfaceStore.visible(context.attributes.deviceId, session: context.state.sessionId) {
        SurfaceLockScreen(state: context.state, deviceId: context.attributes.deviceId, stale: context.isStale)
          .widgetURL(surfaceURL(context.state.sessionId))
      } else {
        Text("Now Playing").padding()
      }
    } dynamicIsland: { context in
      let current = SurfaceStore.visible(context.attributes.deviceId, session: context.state.sessionId)
      return DynamicIsland {
        DynamicIslandExpandedRegion(.leading, priority: 1) {
          if current {
            SurfaceHeader(state: context.state, stale: context.isStale)
              .frame(width: 180, alignment: .leading)
              .dynamicIsland(verticalPlacement: .belowIfTooWide)
          }
        }
        DynamicIslandExpandedRegion(.bottom) {
          if current {
            VStack(alignment: .leading, spacing: 8) {
              if context.state.durationSeconds > 0 && !context.isStale {
                SurfaceProgress(state: context.state)
              }
              if !context.isStale { SurfaceActions(state: context.state, deviceId: context.attributes.deviceId) }
            }
          }
        }
      } compactLeading: {
          SurfaceLogo().frame(width: 20, height: 20)
      } compactTrailing: {
          if current {
            // Narrow Island presentations can wrap a long timer onto a second line.
            SurfaceTime(state: context.state, stale: context.isStale)
              .font(.system(size: 11, weight: .medium, design: .monospaced))
              .lineLimit(1)
              .minimumScaleFactor(0.55)
          }
      } minimal: {
        SurfaceLogo().frame(width: 18, height: 18)
      }
      .widgetURL(current ? surfaceURL(context.state.sessionId) : nil)
    }
  }
}

private func surfaceURL(_ sessionId: String) -> URL? {
  var components = URLComponents()
  components.scheme = "floppy-expo"
  components.host = "now-playing"
  components.queryItems = [URLQueryItem(name: "session", value: sessionId)]
  return components.url
}

private struct SurfaceLockScreen: View {
  var state: PlaybackSurfaceAttributes.ContentState
  var deviceId: String
  var stale: Bool
  var body: some View {
    SurfaceCardContents(state: state, deviceId: deviceId, stale: stale)
      .frame(maxWidth: 430)
      .frame(height: 140)
      .activityBackgroundTint(Color(red: 0.09, green: 0.09, blue: 0.11))
      .activitySystemActionForegroundColor(.white)
  }
}

private struct SurfaceCardContents: View {
  var state: PlaybackSurfaceAttributes.ContentState
  var deviceId: String
  var stale: Bool
  var body: some View {
    ZStack {
      SurfaceBackdrop(state: state, capAtActions: !stale && !state.actions.isEmpty)
      VStack(alignment: .leading, spacing: 8) {
        SurfaceHeader(state: state, stale: stale)
        if state.durationSeconds > 0 && !stale {
          SurfaceProgress(state: state)
        } else {
          Rectangle().fill(.white.opacity(0.22)).frame(height: 1)
        }
        if !stale { SurfaceActions(state: state, deviceId: deviceId) }
      }
      .padding(.horizontal, 12)
      .padding(.vertical, 16)
      .frame(maxHeight: .infinity, alignment: .bottom)
    }
    .frame(maxWidth: .infinity)
    .foregroundStyle(.white)
  }
}

private struct SurfaceHeader: View {
  var state: PlaybackSurfaceAttributes.ContentState
  var stale: Bool
  var body: some View {
    HStack(alignment: .center, spacing: 8) {
      SurfaceLogo().frame(width: 28, height: 28).accessibilityHidden(true)
      VStack(alignment: .leading, spacing: 3) {
        Text(state.episode.isEmpty ? state.title : "\(state.title) · \(state.episode)")
          .font(.headline).lineLimit(1)
        SurfaceTimeLabel(state: state, stale: stale).foregroundStyle(.white.opacity(0.85))
      }.frame(maxWidth: .infinity, alignment: .leading)
    }
    .foregroundStyle(.white)
  }
}

private struct SurfaceBackdrop: View {
  var state: PlaybackSurfaceAttributes.ContentState
  var capAtActions: Bool
  var body: some View {
    ZStack {
      SurfaceThumbnail(state: state, capAtActions: capAtActions).accessibilityHidden(true)
      LinearGradient(stops: [
        .init(color: .black.opacity(0.85), location: 0),
        .init(color: .black.opacity(0.50), location: 0.40),
        .init(color: .black.opacity(0.08), location: 1),
      ], startPoint: .leading, endPoint: .trailing)
    }
  }
}

private struct SurfaceLogo: View {
  var body: some View {
    if let url = Bundle.main.url(forResource: "FloppySurfaceLogo", withExtension: "png"),
       let image = UIImage(contentsOfFile: url.path) {
      Image(uiImage: image).resizable().scaledToFit()
    } else {
      Image(systemName: "play.fill").foregroundStyle(.white)
    }
  }
}

private struct SurfaceProgress: View {
  var state: PlaybackSurfaceAttributes.ContentState
  var body: some View {
    ProgressView(timerInterval: state.start...state.start.addingTimeInterval(TimeInterval(state.durationSeconds)),
                 countsDown: false, label: { EmptyView() }, currentValueLabel: { EmptyView() })
      .progressViewStyle(.linear)
      .tint(Color(red: 0.39, green: 0.40, blue: 0.95))
      .accessibilityHidden(true)
  }
}

private struct SurfaceTimeLabel: View {
  var state: PlaybackSurfaceAttributes.ContentState
  var stale: Bool
  var body: some View {
    Group {
      if stale {
        Text("Stale")
      } else if state.durationSeconds > 0 {
        Text("\(timerInterval: state.start...state.start.addingTimeInterval(TimeInterval(state.durationSeconds)), countsDown: false) / \(surfaceClock(state.durationSeconds))")
      } else {
        Text(state.start, style: .timer)
      }
    }
    .font(.caption.monospacedDigit())
    .frame(maxWidth: .infinity, alignment: .leading)
  }
}

private func surfaceClock(_ seconds: Int) -> String {
  let hours = seconds / 3600
  let minutes = (seconds % 3600) / 60
  let remainder = seconds % 60
  return hours > 0 ? String(format: "%d:%02d:%02d", hours, minutes, remainder)
    : String(format: "%d:%02d", minutes, remainder)
}

private struct SurfaceThumbnail: View {
  var state: PlaybackSurfaceAttributes.ContentState
  var capAtActions: Bool
  var body: some View {
    GeometryReader { geometry in
      // ActivityKit can propose an unbounded size while measuring a presentation.
      if geometry.size.width.isFinite && geometry.size.height.isFinite,
         geometry.size.width > 0 && geometry.size.height > 0,
         let data = state.artworkKey.flatMap({ SurfaceStore.displayArtwork($0) })
           ?? state.artwork.flatMap({ Data(base64Encoded: $0) }), let image = UIImage(data: data) {
        let bottom = capAtActions ? max(0, geometry.size.height - 38) : geometry.size.height
        let width = min(geometry.size.width * 2 / 3, bottom * 16 / 9)
        let height = width * 9 / 16
        let top = capAtActions ? bottom - height : (bottom - height) / 2
        // Keep the complete landscape image above the action midpoint.
        ZStack(alignment: .topTrailing) {
          Image(uiImage: image).resizable().scaledToFill()
            .frame(width: geometry.size.width, height: geometry.size.height)
            .blur(radius: 28).scaleEffect(1.2)
          Image(uiImage: image).resizable().scaledToFill()
            .frame(width: width, height: height)
            .clipped()
            .mask(LinearGradient(stops: [
              .init(color: .clear, location: 0),
              .init(color: .black.opacity(0.16), location: 0.10),
              .init(color: .black.opacity(0.50), location: 0.20),
              .init(color: .black.opacity(0.85), location: 0.30),
              .init(color: .black, location: 0.40),
              .init(color: .black, location: 0.75),
              .init(color: .black.opacity(0.70), location: 0.85),
              .init(color: .black.opacity(0.20), location: 0.93),
              .init(color: .clear, location: 1),
            ], startPoint: .leading, endPoint: .trailing))
            .mask(LinearGradient(stops: [
              .init(color: .clear, location: 0),
              .init(color: .black.opacity(0.22), location: 0.08),
              .init(color: .black.opacity(0.80), location: 0.16),
              .init(color: .black, location: 0.25),
              .init(color: .black, location: 0.75),
              .init(color: .black.opacity(0.80), location: 0.84),
              .init(color: .black.opacity(0.22), location: 0.92),
              .init(color: .clear, location: 1),
            ], startPoint: .top, endPoint: .bottom))
            .offset(y: top)
        }
        .frame(width: geometry.size.width, height: geometry.size.height).clipped()
      } else {
        ZStack {
          Color(red: 0.25, green: 0.25, blue: 0.29)
          Image(systemName: "play.fill").foregroundStyle(.white.opacity(0.8))
        }
      }
    }
  }
}

private struct SurfaceTime: View {
  var state: PlaybackSurfaceAttributes.ContentState
  var stale: Bool
  var body: some View {
    if stale {
      Text("Stale").foregroundStyle(.secondary)
    } else if state.durationSeconds > 0 {
      Text(timerInterval: state.start...state.start.addingTimeInterval(TimeInterval(state.durationSeconds)),
           countsDown: false).monospacedDigit()
    } else {
      Text(state.start, style: .timer).monospacedDigit()
    }
  }
}

private struct SurfaceActions: View {
  var state: PlaybackSurfaceAttributes.ContentState
  var deviceId: String
  var body: some View {
    if #available(iOS 17.0, *) {
      HStack(spacing: 8) {
        ForEach(state.actions, id: \.self) { action in
          if state.actions.count == 2 && action == "stop" {
            Spacer(minLength: 0).frame(maxWidth: .infinity)
          }
          Button(intent: PlaybackSurfaceIntent(action: action, actionRef: state.actionRef, deviceId: deviceId)) {
            Label(label(action), systemImage: symbol(action))
              .font(.subheadline.weight(.semibold))
              .frame(maxWidth: .infinity, minHeight: 44)
              .foregroundStyle(color(action))
              .background {
                // Match the detail score chips' translucent fill and border. The
                // dark backing keeps the labels readable over bright artwork.
                Capsule().fill(.black.opacity(0.78))
                  .overlay { Capsule().fill(tint(action).opacity(0.10)) }
                  .overlay { Capsule().strokeBorder(tint(action).opacity(0.26), lineWidth: 1) }
              }
              .contentShape(Rectangle())
          }
          .buttonStyle(.plain)
          .accessibilityLabel(Text(label(action)))
        }
      }
    }
  }

  private func label(_ action: String) -> String {
    action == "finish" || action == "stop" ? "Done" : action.capitalized
  }

  private func color(_ action: String) -> Color {
    switch action {
    case "pause": return Color(red: 0.51, green: 0.55, blue: 0.97)
    case "finish", "stop": return Color(red: 0.34, green: 0.89, blue: 0.56)
    case "cancel": return Color(red: 0.99, green: 0.51, blue: 0.51)
    default: return .indigo
    }
  }

  private func tint(_ action: String) -> Color {
    switch action {
    case "pause": return Color(red: 129 / 255.0, green: 140 / 255.0, blue: 248 / 255.0)
    case "finish", "stop": return Color(red: 74 / 255.0, green: 222 / 255.0, blue: 128 / 255.0)
    default: return Color(red: 248 / 255.0, green: 113 / 255.0, blue: 113 / 255.0)
    }
  }

  private func symbol(_ action: String) -> String {
    switch action {
    case "pause": return "pause.fill"
    case "finish", "stop": return "checkmark"
    default: return "xmark"
    }
  }
}

import AppKit
import MusicRenameCore
import SwiftUI

@main
struct MusicRenameApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @State private var model: AppModel

    init() {
        let model = AppModel(bridge: Self.makeBridge(), system: MacActions())
        _model = State(initialValue: model)
        AppDelegate.model = model
        #if DEBUG
            Snapshots.runIfAsked(model)
        #endif
    }

    var body: some Scene {
        Window(L.appName, id: "main") {
            RootView(model: model)
                .frame(minWidth: 780, minHeight: 540)
        }
        .defaultSize(width: 920, height: 640)
        .commands {
            CommandGroup(replacing: .newItem) {}
            CommandGroup(replacing: .help) {
                Button(L.Start.privacy) { showPrivacy() }
            }
        }
    }

    private func showPrivacy() {
        let alert = NSAlert()
        alert.messageText = L.Start.privacy
        alert.informativeText = L.Start.privacyBody
        alert.runModal()
    }

    private static func makeBridge() -> BridgeRunning {
        #if DEBUG
            if let demo = DemoBridge.fromArguments() { return demo }
        #endif
        let resources = Bundle.main.resourceURL ?? Bundle.main.bundleURL
        return ProcessBridge(
            python: resources.appendingPathComponent("python/bin/python3.12"),
            script: resources.appendingPathComponent("app/run_bridge.py"))
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    static var model: AppModel?

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let model = Self.model else { return .terminateNow }
        model.cancelScan()
        guard model.isWriting else { return .terminateNow }
        let alert = NSAlert()
        alert.messageText = L.Writing.quitTitle
        alert.informativeText = L.Writing.quitBody
        alert.addButton(withTitle: L.Writing.stay)
        alert.addButton(withTitle: L.Writing.quit)
        return alert.runModal() == .alertFirstButtonReturn ? .terminateCancel : .terminateNow
    }
}

@MainActor
struct MacActions: SystemActions {
    private static let musicID = "com.apple.Music"
    private static let automationSettings =
        "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation"

    func openMusic() async {
        guard let url = NSWorkspace.shared.urlForApplication(withBundleIdentifier: Self.musicID)
        else { return }
        let options = NSWorkspace.OpenConfiguration()
        options.activates = false
        let app = try? await NSWorkspace.shared.openApplication(at: url, configuration: options)
        // Launching returns before Music answers scripts.
        for _ in 0..<50 where app?.isFinishedLaunching == false {
            try? await Task.sleep(for: .milliseconds(200))
        }
    }

    func openAutomationSettings() {
        if let url = URL(string: Self.automationSettings) { NSWorkspace.shared.open(url) }
    }

    func keepAwake() -> NSObjectProtocol {
        ProcessInfo.processInfo.beginActivity(
            options: [.userInitiated, .idleSystemSleepDisabled], reason: L.appName)
    }

    func allowSleep(_ token: NSObjectProtocol) { ProcessInfo.processInfo.endActivity(token) }
}

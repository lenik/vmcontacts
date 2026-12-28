import Flutter
import UIKit

@main
@objc class AppDelegate: FlutterAppDelegate, FlutterImplicitEngineDelegate {
  override func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
  ) -> Bool {
    return super.application(application, didFinishLaunchingWithOptions: launchOptions)
  }

  func didInitializeImplicitFlutterEngine(_ engineBridge: FlutterImplicitEngineBridge) {
    GeneratedPluginRegistrant.register(with: engineBridge.pluginRegistry)
    guard let messenger = engineBridge.pluginRegistry.registrar(forPlugin: "vmcontacts.core")?.messenger() else {
      return
    }
    let channel = FlutterMethodChannel(name: "vmcontacts/core", binaryMessenger: messenger)
    channel.setMethodCallHandler { _, result in
      // Vmc.xcframework from `gomobile bind -target=ios` is produced on macOS.
      result(FlutterError(code: "core", message: "Link the iOS gomobile framework on a Mac.", details: nil))
    }
  }
}

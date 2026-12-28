package net.bodz.vmcontacts

import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel
import vmc.Vmc

class MainActivity : FlutterActivity() {
    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, "vmcontacts/core")
            .setMethodCallHandler { call, result ->
                try {
                    when (call.method) {
                        "start" -> result.success(Vmc.start(call.arguments as String))
                        "stop" -> {
                            Vmc.stop()
                            result.success(null)
                        }
                        "origin" -> result.success(Vmc.origin())
                        else -> result.notImplemented()
                    }
                } catch (e: Exception) {
                    result.error("core", e.message, null)
                }
            }
    }
}

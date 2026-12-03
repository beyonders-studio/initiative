import Capacitor
import Foundation
import WidgetKit

/// Hands the home-screen widgets (the HomeWidgets extension) what they need to draw the person's
/// Home widgets: the server's API address, the device's key for it and the Home widgets on offer,
/// kept in `WidgetStore`.
@objc(PhoneWidgetsPlugin)
public class PhoneWidgetsPlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "PhoneWidgetsPlugin"
    public let jsName = "PhoneWidgets"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "placed", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "sync", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "clear", returnType: CAPPluginReturnPromise)
    ]

    /// Resolves `{count, keyed}`: how many of the app's widgets are on the home screen, and whether
    /// a key the server has not refused is kept.
    @objc func placed(_ call: CAPPluginCall) {
        WidgetCenter.shared.getCurrentConfigurations { result in
            switch result {
            case .success(let widgets):
                call.resolve(["count": widgets.count, "keyed": WidgetStore.keyed])
            case .failure(let error):
                call.reject(error.localizedDescription)
            }
        }
    }

    /// Keeps `server`, the `widgets` on offer and whether the server has them `off`, and `key` when
    /// it is a string (null or absent keeps the one already kept), then has every widget draw again.
    @objc func sync(_ call: CAPPluginCall) {
        guard let server = call.getString("server"),
              let widgets = call.getArray("widgets"),
              JSONSerialization.isValidJSONObject(widgets),
              let entries = try? JSONSerialization.data(withJSONObject: widgets)
        else {
            call.reject("sync takes a server and a list of widgets")
            return
        }
        if let key = call.getString("key"), !WidgetStore.save(key: key) {
            call.reject("The key could not be kept")
            return
        }
        WidgetStore.save(server: server, entries: entries, off: call.getBool("off", false))
        WidgetCenter.shared.reloadAllTimelines()
        call.resolve()
    }

    /// Forgets the server, the key, the Home widgets and the scenes kept for them.
    @objc func clear(_ call: CAPPluginCall) {
        WidgetStore.clear()
        WidgetCenter.shared.reloadAllTimelines()
        call.resolve()
    }
}

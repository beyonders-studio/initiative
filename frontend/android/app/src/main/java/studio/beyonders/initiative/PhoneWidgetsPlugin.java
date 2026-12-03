package studio.beyonders.initiative;

import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/**
 * Hands the home-screen widgets what they need from the app: the server's API base, the device
 * key and the person's Home widgets to choose from. Every sync redraws and refetches the placed
 * widgets; clear() is sign-out, after which they show the signed-out state.
 */
@CapacitorPlugin(name = "PhoneWidgets")
public class PhoneWidgetsPlugin extends Plugin {

    /** Resolves {count, keyed}: how many of this app's widgets are on the home screen, and whether a key the server has not refused is stored. */
    @PluginMethod
    public void placed(PluginCall call) {
        JSObject result = new JSObject();
        result.put("count", PhoneWidgetProvider.placed(getContext()).length);
        result.put("keyed", new PhoneWidgetStore(getContext()).keyed());
        call.resolve(result);
    }

    /** Stores {server, key?, off, widgets}, where a null or absent key keeps the stored one, then refreshes every widget. */
    @PluginMethod
    public void sync(PluginCall call) {
        String server = call.getString("server");
        JSArray widgets = call.getArray("widgets");
        if (server == null || server.isEmpty() || widgets == null) {
            call.reject("server and widgets are required");
            return;
        }
        new PhoneWidgetStore(getContext()).sync(server, call.getString("key"), Boolean.TRUE.equals(call.getBoolean("off", false)), widgets);
        PhoneWidgetProvider.refresh(getContext(), null);
        call.resolve();
    }

    /** Forgets the server, key, entries and drawn scenes, then redraws every widget signed out. */
    @PluginMethod
    public void clear(PluginCall call) {
        new PhoneWidgetStore(getContext()).clear();
        PhoneWidgetProvider.refresh(getContext(), null);
        call.resolve();
    }
}

package studio.beyonders.initiative;

import android.os.Bundle;
import android.view.View;
import android.webkit.CookieManager;
import androidx.core.view.ViewCompat;
import com.getcapacitor.BridgeActivity;
import java.io.File;

public class MainActivity extends BridgeActivity {
    @Override
    public void onCreate(Bundle savedInstanceState) {
        // Register custom plugins BEFORE super.onCreate() so they're available to the bridge
        registerPlugin(FirebaseRuntimePlugin.class);
        registerPlugin(AppEnvironmentPlugin.class);
        registerPlugin(SecureStoragePlugin.class);
        registerPlugin(PhoneWidgetsPlugin.class);

        // Switch from splash theme to main theme with edge-to-edge attributes
        setTheme(R.style.AppTheme_NoActionBar);
        super.onCreate(savedInstanceState);

        // Clear the built-in Capacitor SystemBars plugin's inset listener on the WebView parent.
        // Both SystemBars (CoordinatorLayout padding) and @capacitor-community/safe-area (decor
        // view padding) apply bottom insets, causing a double offset when the keyboard opens.
        // The safe-area plugin handles all inset management, so remove the built-in one.
        View webViewParent = (View) getBridge().getWebView().getParent();
        ViewCompat.setOnApplyWindowInsetsListener(webViewParent, null);
        webViewParent.requestApplyInsets();

        // A plug-in's page runs in a frame on its own origin and keeps its session in a cookie,
        // which the WebView counts as third-party and drops unless told otherwise. Capacitor 8
        // allowed them as a side effect of its Cordova layer; Capacitor 9 has none, so say it here.
        CookieManager.getInstance().setAcceptThirdPartyCookies(getBridge().getWebView(), true);

        // Create notification channels for push notifications
        NotificationChannelManager.createNotificationChannels(this);

        // A fresh start, so nothing is still being printed.
        if (savedInstanceState == null) {
            clearPrintedFiles();
        }
    }

    /** The printer plugin writes each PDF it prints to the cache and leaves it there. */
    private void clearPrintedFiles() {
        File[] printed = getCacheDir().listFiles((dir, name) -> name.startsWith("print_temp"));
        if (printed == null) {
            return;
        }
        for (File file : printed) {
            file.delete();
        }
    }
}

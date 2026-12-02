package studio.beyonders.initiative;

import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.appwidget.AppWidgetProviderInfo;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.util.Log;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Iterator;
import java.util.TimeZone;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * The "Initiative" home-screen widget. Each placed widget shows one of the person's Home widgets:
 * on every update it draws what it already knows, then fetches the scene from
 * GET {server}/me/widgets/{type} with the device key and draws that. When the server cannot be
 * reached the last scene stays; when it refuses the key every placed widget shows the signed-out
 * state.
 */
public class PhoneWidgetProvider extends AppWidgetProvider {

    private static final String TAG = "PhoneWidgets";
    private static final ExecutorService EXECUTOR = Executors.newCachedThreadPool();
    private static final int TIMEOUT_MS = 10_000;
    private static final int MAX_BODY_BYTES = 1 << 20;
    /** Height in dp of a list row, and of the header and padding above the rows. */
    private static final int ROW_DP = 48;
    private static final int CHROME_DP = 52;
    /** Used when the launcher has not said how tall the widget is: two cells. */
    private static final int DEFAULT_HEIGHT_DP = 180;
    private static final int MAX_ROWS = 20;

    /** Redraws and refetches the given widgets, or every placed one when ids is null. */
    static void refresh(Context context, int[] ids) {
        Intent intent = new Intent(context, PhoneWidgetProvider.class)
            .setAction(AppWidgetManager.ACTION_APPWIDGET_UPDATE)
            .putExtra(AppWidgetManager.EXTRA_APPWIDGET_IDS, ids != null ? ids : placed(context));
        context.sendBroadcast(intent);
    }

    static int[] placed(Context context) {
        return AppWidgetManager.getInstance(context).getAppWidgetIds(new ComponentName(context, PhoneWidgetProvider.class));
    }

    /** Whether the id belongs to one of this app's widgets. */
    static boolean isOurs(Context context, int widgetId) {
        AppWidgetProviderInfo info = AppWidgetManager.getInstance(context).getAppWidgetInfo(widgetId);
        return info != null && new ComponentName(context, PhoneWidgetProvider.class).equals(info.provider);
    }

    @Override
    public void onUpdate(Context context, AppWidgetManager manager, int[] ids) {
        update(context, ids);
    }

    /** A resize can change how many rows fit, so the widget is fetched again. */
    @Override
    public void onAppWidgetOptionsChanged(Context context, AppWidgetManager manager, int widgetId, Bundle options) {
        update(context, new int[] { widgetId });
    }

    @Override
    public void onDeleted(Context context, int[] ids) {
        new PhoneWidgetStore(context).forget(ids);
    }

    /** Updates off the main thread, keeping the broadcast alive until every widget is done. */
    private void update(Context context, int[] ids) {
        if (ids.length == 0) {
            return;
        }
        PendingResult pending = goAsync();
        Context app = context.getApplicationContext();
        AtomicInteger left = new AtomicInteger(ids.length);
        for (int id : ids) {
            EXECUTOR.execute(() -> {
                try {
                    updateWidget(app, id);
                } catch (RuntimeException e) {
                    Log.w(TAG, "Widget update failed", e);
                } finally {
                    if (left.decrementAndGet() == 0) {
                        pending.finish();
                    }
                }
            });
        }
    }

    /** Draws the widget from what is stored, then fetches its scene and draws again. */
    private static void updateWidget(Context context, int widgetId) {
        AppWidgetManager manager = AppWidgetManager.getInstance(context);
        PhoneWidgetViews.draw(context, manager, widgetId);

        PhoneWidgetStore store = new PhoneWidgetStore(context);
        String server = store.server();
        String key = store.key();
        PhoneWidgetStore.Entry entry = store.entry(widgetId);
        if (server == null || key == null || entry == null) {
            return;
        }

        int asked = store.ask(widgetId);
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(sceneUrl(server, entry, rows(manager, widgetId))).openConnection();
            connection.setConnectTimeout(TIMEOUT_MS);
            connection.setReadTimeout(TIMEOUT_MS);
            // The request goes only to the server the app named.
            connection.setInstanceFollowRedirects(false);
            connection.setRequestProperty("Authorization", "Bearer " + key);
            connection.setRequestProperty("Accept", "application/json");
            int status = connection.getResponseCode();
            if (status == HttpURLConnection.HTTP_UNAUTHORIZED || status == HttpURLConnection.HTTP_FORBIDDEN) {
                store.refuse(key);
                for (int id : placed(context)) {
                    PhoneWidgetViews.draw(context, manager, id);
                }
                return;
            } else if (status == HttpURLConnection.HTTP_OK) {
                store.putScene(widgetId, key, asked, new JSONObject(body(connection)).getJSONObject("scene"));
            } else {
                return;
            }
        } catch (IOException | JSONException e) {
            // Unreachable or unreadable: the last scene drawn stays.
            return;
        } finally {
            if (connection != null) {
                connection.disconnect();
            }
        }
        PhoneWidgetViews.draw(context, manager, widgetId);
    }

    /** {server}/me/widgets/{type}?{query}&limit={rows}&tz={zone}, an array value repeating its parameter. */
    private static String sceneUrl(String server, PhoneWidgetStore.Entry entry, int rows) {
        Uri.Builder url = Uri.parse(server).buildUpon().appendPath("me").appendPath("widgets").appendPath(entry.type);
        Iterator<String> names = entry.query.keys();
        while (names.hasNext()) {
            String name = names.next();
            Object value = entry.query.opt(name);
            if (value instanceof JSONArray) {
                JSONArray values = (JSONArray) value;
                for (int i = 0; i < values.length(); i++) {
                    if (values.opt(i) instanceof String) {
                        url.appendQueryParameter(name, values.optString(i));
                    }
                }
            } else if (value instanceof String) {
                url.appendQueryParameter(name, (String) value);
            }
        }
        return url.appendQueryParameter("limit", String.valueOf(rows)).appendQueryParameter("tz", TimeZone.getDefault().getID()).build().toString();
    }

    /** How many list rows fit the widget's current height, from 1 to 20. */
    private static int rows(AppWidgetManager manager, int widgetId) {
        Bundle options = manager.getAppWidgetOptions(widgetId);
        int height = Math.max(options.getInt(AppWidgetManager.OPTION_APPWIDGET_MIN_HEIGHT), options.getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT));
        if (height <= 0) {
            height = DEFAULT_HEIGHT_DP;
        }
        return Math.max(1, Math.min(MAX_ROWS, (height - CHROME_DP) / ROW_DP));
    }

    private static String body(HttpURLConnection connection) throws IOException {
        try (InputStream in = connection.getInputStream()) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buffer = new byte[8192];
            int read;
            while ((read = in.read(buffer)) != -1) {
                out.write(buffer, 0, read);
                if (out.size() > MAX_BODY_BYTES) {
                    throw new IOException("Scene too large");
                }
            }
            return new String(out.toByteArray(), StandardCharsets.UTF_8);
        }
    }
}

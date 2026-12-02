package studio.beyonders.initiative;

import android.content.Context;
import android.content.SharedPreferences;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * What the home-screen widgets know, in an app-private preferences file of their own, left out
 * of backups like the account's credentials (res/xml/data_extraction_rules.xml): the server's API
 * base, the device key, the person's Home widgets as the app last listed them, and for each placed
 * widget the Home widget it shows and the scene it last drew.
 */
final class PhoneWidgetStore {

    static final String FILE = "phone_widgets";

    private static final String SERVER = "server";
    private static final String KEY = "key";
    private static final String ENTRIES = "entries";
    /** Set when the person signed out or the server refused the key; a new key clears it. */
    private static final String SIGNED_OUT = "signed_out";
    /** Set while the server has phone widgets off. */
    private static final String OFF = "off";
    private static final String WIDGET = "widget.";
    private static final String VIEW = ".view";
    private static final String ID = ".id";
    private static final String SCENE = ".scene";

    /** Writes that depend on the key are checked and made together, across every instance. */
    private static final Object LOCK = new Object();

    /** The newest request made for each widget; an older one's reply is not kept. */
    private static final Map<Integer, Integer> ASKED = new HashMap<>();

    /** One of the person's Home widgets, as the app hands it over. */
    static final class Entry {

        final String view;
        final String viewName;
        final String id;
        final String type;
        final String title;
        final JSONObject query;

        private Entry(JSONObject entry) {
            view = string(entry, "view");
            id = string(entry, "id");
            type = string(entry, "type");
            String name = string(entry, "viewName");
            String heading = string(entry, "title");
            JSONObject params = entry.optJSONObject("query");
            viewName = name != null ? name : "";
            title = heading != null ? heading : "";
            query = params != null ? params : new JSONObject();
        }
    }

    private final SharedPreferences prefs;

    PhoneWidgetStore(Context context) {
        prefs = context.getSharedPreferences(FILE, Context.MODE_PRIVATE);
    }

    String server() {
        return prefs.getString(SERVER, null);
    }

    String key() {
        return prefs.getString(KEY, null);
    }

    /** True once the app has synced without ever handing over a key, after sign-out, or after the server refused the key. */
    boolean signedOut() {
        return prefs.getBoolean(SIGNED_OUT, false) || (key() == null && server() != null);
    }

    /** A key is stored and the server has not refused it. */
    boolean keyed() {
        return key() != null && !prefs.getBoolean(SIGNED_OUT, false);
    }

    boolean off() {
        return prefs.getBoolean(OFF, false);
    }

    /**
     * Stores what the app hands over. A null key keeps the stored one; another key or server starts
     * the drawn scenes afresh. off says the server has phone widgets off.
     */
    void sync(String server, String key, boolean off, JSONArray entries) {
        synchronized (LOCK) {
            SharedPreferences.Editor editor = prefs.edit();
            if (!Objects.equals(server, server()) || (key != null && !key.equals(key()))) {
                removeScenes(editor);
            }
            editor.putString(SERVER, server).putString(ENTRIES, entries.toString()).putBoolean(OFF, off);
            outdate();
            if (key != null) {
                editor.putString(KEY, key).remove(SIGNED_OUT);
            }
            editor.commit();
        }
    }

    /**
     * Forgets the server, the key, the entries and every drawn scene. Which Home widget each placed
     * widget shows stays, so the same ones come back when the person signs in again.
     */
    void clear() {
        synchronized (LOCK) {
            SharedPreferences.Editor editor = prefs.edit().remove(SERVER).remove(KEY).remove(ENTRIES).remove(OFF).putBoolean(SIGNED_OUT, true);
            removeScenes(editor);
            outdate();
            editor.commit();
        }
    }

    private void removeScenes(SharedPreferences.Editor editor) {
        for (String name : prefs.getAll().keySet()) {
            if (name.startsWith(WIDGET) && name.endsWith(SCENE)) {
                editor.remove(name);
            }
        }
    }

    List<Entry> entries() {
        List<Entry> entries = new ArrayList<>();
        try {
            JSONArray stored = new JSONArray(prefs.getString(ENTRIES, "[]"));
            for (int i = 0; i < stored.length(); i++) {
                JSONObject entry = stored.optJSONObject(i);
                if (entry != null && string(entry, "view") != null && string(entry, "id") != null && string(entry, "type") != null) {
                    entries.add(new Entry(entry));
                }
            }
        } catch (JSONException e) {
            // Nothing usable stored; the app's next sync replaces it.
        }
        return entries;
    }

    boolean chose(int widgetId) {
        return prefs.contains(WIDGET + widgetId + VIEW);
    }

    /** The entry the widget shows, looked up in the latest list; null when it is gone or none was chosen. */
    Entry entry(int widgetId) {
        String view = prefs.getString(WIDGET + widgetId + VIEW, null);
        String id = prefs.getString(WIDGET + widgetId + ID, null);
        for (Entry entry : entries()) {
            if (entry.view.equals(view) && entry.id.equals(id)) {
                return entry;
            }
        }
        return null;
    }

    void choose(int widgetId, Entry entry) {
        synchronized (LOCK) {
            prefs.edit().putString(WIDGET + widgetId + VIEW, entry.view).putString(WIDGET + widgetId + ID, entry.id).remove(WIDGET + widgetId + SCENE).commit();
            number(widgetId);
        }
    }

    JSONObject scene(int widgetId) {
        String scene = prefs.getString(WIDGET + widgetId + SCENE, null);
        if (scene == null) {
            return null;
        }
        try {
            return new JSONObject(scene);
        } catch (JSONException e) {
            return null;
        }
    }

    /** A new choice, new Home widgets or a sign-out leave every request already made out of date. */
    private static void outdate() {
        for (Map.Entry<Integer, Integer> asked : ASKED.entrySet()) {
            asked.setValue(asked.getValue() + 1);
        }
    }

    /** What one request for a widget's scene is made with, read and numbered together. */
    static final class Ask {
        final String server;
        final String key;
        final Entry entry;
        final int number;

        private Ask(String server, String key, Entry entry, int number) {
            this.server = server;
            this.key = key;
            this.entry = entry;
            this.number = number;
        }
    }

    /**
     * The server, key and chosen Home widget a request for the widget's scene is made with, and its
     * number, newest last, all read in one step; null when there is nothing to ask.
     */
    Ask ask(int widgetId) {
        synchronized (LOCK) {
            String server = server();
            String key = key();
            Entry entry = entry(widgetId);
            return server == null || key == null || entry == null ? null : new Ask(server, key, entry, number(widgetId));
        }
    }

    /** The widget's next request number; choosing another Home widget takes one too, so a reply already on its way is not kept. */
    private static int number(int widgetId) {
        Integer last = ASKED.get(widgetId);
        int number = last == null ? 1 : last + 1;
        ASKED.put(widgetId, number);
        return number;
    }

    /**
     * Keeps a scene fetched with this key by the widget's newest request, unless the key changed or
     * was forgotten meanwhile.
     */
    void putScene(int widgetId, String key, int asked, JSONObject scene) {
        synchronized (LOCK) {
            if (key.equals(key()) && Integer.valueOf(asked).equals(ASKED.get(widgetId))) {
                prefs.edit().putString(WIDGET + widgetId + SCENE, scene.toString()).remove(SIGNED_OUT).commit();
            }
        }
    }

    /** The server refused this key: every drawn scene goes, and the widgets show the signed-out state until a scene arrives again. */
    void refuse(String key) {
        synchronized (LOCK) {
            if (key.equals(key())) {
                SharedPreferences.Editor editor = prefs.edit().putBoolean(SIGNED_OUT, true);
                removeScenes(editor);
                editor.commit();
            }
        }
    }

    void forget(int[] widgetIds) {
        SharedPreferences.Editor editor = prefs.edit();
        for (int widgetId : widgetIds) {
            editor.remove(WIDGET + widgetId + VIEW).remove(WIDGET + widgetId + ID).remove(WIDGET + widgetId + SCENE);
        }
        editor.apply();
    }

    /** A string member, or null when it is absent, null or not a string. */
    static String string(JSONObject object, String name) {
        Object value = object.opt(name);
        return value instanceof String ? (String) value : null;
    }
}

package studio.beyonders.initiative;

import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.content.Context;
import android.content.Intent;
import android.graphics.Typeface;
import android.icu.text.CompactDecimalFormat;
import android.net.Uri;
import android.os.Build;
import android.text.SpannableString;
import android.text.Spanned;
import android.text.TextUtils;
import android.text.format.DateUtils;
import android.text.style.StyleSpan;
import android.util.TypedValue;
import android.view.View;
import android.widget.RemoteViews;
import java.text.NumberFormat;
import java.util.ArrayList;
import java.util.Currency;
import java.util.Formatter;
import java.util.List;
import java.util.Locale;
import java.util.TimeZone;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * Draws a home-screen widget with RemoteViews: one of its states (signed out, not set up yet, no
 * Home widget chosen, the chosen one removed from Home), or the scene the server last sent for it.
 *
 * A scene draws what RemoteViews can hold. A list at its root scrolls (its rows come from
 * PhoneWidgetListService); a metric, progress bar, text or empty message draws alone or in
 * stacks of them, where a row's children share its width equally and a column's sit one under
 * another, whatever weights or gap the scene names. A list inside a stack, a progress bar's
 * target, and every other node kind draw nothing. Below Android 12 a tone's colour is resolved
 * when the widget is drawn, so it follows a light or dark switch at the next refresh.
 */
final class PhoneWidgetViews {

    /** Initiative's Home, which the widget's header opens. */
    static final Uri HOME = Uri.parse("initiative://open/");

    private static final String SEPARATOR = " · ";
    /** How deeply stacks nest in a scene the server sends. */
    private static final int MAX_DEPTH = 4;
    private static final long[] DURATION_SIZES = { 86_400_000L, 3_600_000L, 60_000L, 1_000L };
    private static final String[] DURATION_SUFFIXES = { "d", "h", "m", "s" };

    private PhoneWidgetViews() {}

    /** Draws the widget from what the store holds now. */
    @SuppressWarnings("deprecation") // notifyAppWidgetViewDataChanged: the collection API that reaches back to Android 7
    static void draw(Context context, AppWidgetManager manager, int widgetId) {
        PhoneWidgetStore store = new PhoneWidgetStore(context);
        RemoteViews views = new RemoteViews(context.getPackageName(), R.layout.phone_widget);
        // The host may apply these onto the views it already shows, so every part is set each time.
        views.setViewVisibility(R.id.phone_widget_list, View.GONE);
        views.setViewVisibility(R.id.phone_widget_content, View.GONE);
        views.removeAllViews(R.id.phone_widget_content);

        PhoneWidgetStore.Entry entry = store.entry(widgetId);
        boolean list = false;
        if (store.off()) {
            state(context, views, R.string.phone_widget_off, launch(context));
        } else if (store.signedOut()) {
            state(context, views, R.string.phone_widget_sign_in, launch(context));
        } else if (store.key() == null || store.entries().isEmpty()) {
            state(context, views, R.string.phone_widget_set_up, launch(context));
        } else if (!store.chose(widgetId)) {
            state(context, views, R.string.phone_widget_choose, picker(context, widgetId));
        } else if (entry == null) {
            state(context, views, R.string.phone_widget_removed, picker(context, widgetId));
        } else {
            list = scene(context, views, widgetId, entry, store.scene(widgetId));
        }

        manager.updateAppWidget(widgetId, views);
        if (list) {
            manager.notifyAppWidgetViewDataChanged(widgetId, R.id.phone_widget_list);
        }
    }

    /** One list row: the card's title, then its date, caption and chips, with its tone on the left edge. */
    static RemoteViews card(Context context, JSONObject card) {
        RemoteViews row = new RemoteViews(context.getPackageName(), R.layout.phone_widget_row);
        String title = PhoneWidgetStore.string(card, "title");
        row.setTextViewText(R.id.phone_widget_row_title, title != null ? title : "");

        List<String> detail = new ArrayList<>();
        Object date = card.opt("date");
        if (date instanceof Number) {
            boolean calendarDay = card.optBoolean("date_only");
            detail.add(date(context, ((Number) date).longValue(), calendarDay, !calendarDay));
        }
        addText(detail, PhoneWidgetStore.string(card, "caption"));
        JSONArray chips = card.optJSONArray("chips");
        for (int i = 0; chips != null && i < chips.length(); i++) {
            Object chip = chips.opt(i);
            if (chip instanceof String) {
                addText(detail, (String) chip);
            }
        }
        show(row, R.id.phone_widget_row_detail, TextUtils.join(SEPARATOR, detail));

        int tone = tone(PhoneWidgetStore.string(card, "tone"));
        row.setViewVisibility(R.id.phone_widget_row_edge, tone != 0 ? View.VISIBLE : View.INVISIBLE);
        if (tone != 0) {
            color(context, row, R.id.phone_widget_row_edge, "setBackgroundColor", tone);
        }
        row.setOnClickFillInIntent(R.id.phone_widget_row, new Intent().setData(itemUri(card.optJSONObject("open"))));
        return row;
    }

    /** The list's last row when the server holds more than it sent. */
    static RemoteViews more(Context context, int count) {
        RemoteViews row = new RemoteViews(context.getPackageName(), R.layout.phone_widget_more);
        row.setTextViewText(R.id.phone_widget_more, context.getResources().getQuantityString(R.plurals.phone_widget_more, count, count));
        row.setOnClickFillInIntent(R.id.phone_widget_more, new Intent().setData(HOME));
        return row;
    }

    /** Opens the app where it opens from the launcher. */
    static Intent launchIntent(Context context) {
        return new Intent(context, MainActivity.class)
            .setAction(Intent.ACTION_MAIN)
            .addCategory(Intent.CATEGORY_LAUNCHER)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
    }

    private static void state(Context context, RemoteViews views, int message, PendingIntent tap) {
        views.setViewVisibility(R.id.phone_widget_title, View.GONE);
        views.setTextViewText(R.id.phone_widget_message, context.getString(message));
        views.setViewVisibility(R.id.phone_widget_message, View.VISIBLE);
        views.setOnClickPendingIntent(android.R.id.background, tap);
    }

    /** Draws the scene under the entry's title, and says whether it is a list. */
    @SuppressWarnings("deprecation") // setRemoteAdapter(Intent): the collection API that reaches back to Android 7
    private static boolean scene(Context context, RemoteViews views, int widgetId, PhoneWidgetStore.Entry entry, JSONObject scene) {
        views.setTextViewText(R.id.phone_widget_title, entry.title);
        views.setViewVisibility(R.id.phone_widget_title, View.VISIBLE);
        views.setViewVisibility(R.id.phone_widget_message, View.GONE);
        views.setOnClickPendingIntent(android.R.id.background, open(context, HOME));
        if (scene == null) {
            return false;
        }

        if ("list".equals(scene.optString("kind"))) {
            Intent rows = new Intent(context, PhoneWidgetListService.class).putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, widgetId);
            // Data of its own, so each widget gets its own rows rather than the first widget's.
            rows.setData(Uri.parse(rows.toUri(Intent.URI_INTENT_SCHEME)));
            views.setRemoteAdapter(R.id.phone_widget_list, rows);
            views.setPendingIntentTemplate(R.id.phone_widget_list, template(context));
            views.setViewVisibility(R.id.phone_widget_list, View.VISIBLE);
            return true;
        }

        RemoteViews node = node(context, scene, 1);
        if (node != null) {
            views.addView(R.id.phone_widget_content, node);
            views.setViewVisibility(R.id.phone_widget_content, View.VISIBLE);
        }
        return false;
    }

    private static RemoteViews node(Context context, JSONObject node, int depth) {
        if (node == null || depth > MAX_DEPTH) {
            return null;
        }
        switch (node.optString("kind")) {
            case "metric":
                return metric(context, node);
            case "progress":
                return progress(context, node);
            case "text":
                return text(context, node);
            case "empty":
                return empty(context, node);
            case "stack":
                return stack(context, node, depth);
            default:
                return null;
        }
    }

    private static RemoteViews metric(Context context, JSONObject node) {
        RemoteViews views = new RemoteViews(context.getPackageName(), R.layout.phone_widget_metric);
        views.setTextViewText(R.id.phone_widget_metric_value, number(context, node.optDouble("value"), PhoneWidgetStore.string(node, "format")));
        int tone = textTone(PhoneWidgetStore.string(node, "tone"));
        if (tone != 0) {
            color(context, views, R.id.phone_widget_metric_value, "setTextColor", tone);
        }
        show(views, R.id.phone_widget_metric_label, PhoneWidgetStore.string(node, "label"));
        show(views, R.id.phone_widget_metric_caption, PhoneWidgetStore.string(node, "caption"));
        return views;
    }

    private static RemoteViews progress(Context context, JSONObject node) {
        double min = node.optDouble("min", 0);
        double max = node.optDouble("max", 100);
        double span = max - min;
        // An empty range reads as complete, the way "0 of 0 tasks" does.
        double fraction = span <= 0 ? 1 : Math.min(1, Math.max(0, (node.optDouble("value", min) - min) / span));

        RemoteViews views = new RemoteViews(context.getPackageName(), R.layout.phone_widget_progress);
        show(views, R.id.phone_widget_progress_label, PhoneWidgetStore.string(node, "label"));
        views.setTextViewText(R.id.phone_widget_progress_value, number(context, fraction, "percent"));
        views.setInt(R.id.phone_widget_progress_fill, "setImageLevel", (int) Math.round(fraction * 10_000));
        int tone = tone(PhoneWidgetStore.string(node, "tone"));
        if (tone != 0) {
            color(context, views, R.id.phone_widget_progress_fill, "setColorFilter", tone);
        }
        show(views, R.id.phone_widget_progress_caption, PhoneWidgetStore.string(node, "caption"));
        return views;
    }

    private static RemoteViews text(Context context, JSONObject node) {
        String text = PhoneWidgetStore.string(node, "text");
        if (text == null || text.isEmpty()) {
            return null;
        }
        String variant = PhoneWidgetStore.string(node, "variant");
        int tone = textTone(PhoneWidgetStore.string(node, "tone"));
        RemoteViews views = new RemoteViews(context.getPackageName(), R.layout.phone_widget_text);
        if ("heading".equals(variant)) {
            SpannableString bold = new SpannableString(text);
            bold.setSpan(new StyleSpan(Typeface.BOLD), 0, text.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
            views.setTextViewText(R.id.phone_widget_text, bold);
            views.setTextViewTextSize(R.id.phone_widget_text, TypedValue.COMPLEX_UNIT_SP, 18);
        } else {
            views.setTextViewText(R.id.phone_widget_text, text);
            if ("caption".equals(variant)) {
                views.setTextViewTextSize(R.id.phone_widget_text, TypedValue.COMPLEX_UNIT_SP, 12);
                if (tone == 0) {
                    tone = R.color.phone_widget_muted;
                }
            }
        }
        if (tone != 0) {
            color(context, views, R.id.phone_widget_text, "setTextColor", tone);
        }
        return views;
    }

    private static RemoteViews empty(Context context, JSONObject node) {
        String message = PhoneWidgetStore.string(node, "message");
        if (message == null || message.isEmpty()) {
            return null;
        }
        RemoteViews views = new RemoteViews(context.getPackageName(), R.layout.phone_widget_empty);
        views.setTextViewText(R.id.phone_widget_empty, message);
        return views;
    }

    private static RemoteViews stack(Context context, JSONObject node, int depth) {
        boolean row = "row".equals(node.optString("direction"));
        RemoteViews stack = new RemoteViews(context.getPackageName(), row ? R.layout.phone_widget_stack_row : R.layout.phone_widget_stack_column);
        JSONArray children = node.optJSONArray("children");
        for (int i = 0; children != null && i < children.length(); i++) {
            RemoteViews child = node(context, children.optJSONObject(i), depth + 1);
            if (child == null) {
                continue;
            }
            if (row) {
                // A cell of equal weight, so the row's children share its width.
                RemoteViews cell = new RemoteViews(context.getPackageName(), R.layout.phone_widget_cell);
                cell.addView(R.id.phone_widget_cell, child);
                child = cell;
            }
            stack.addView(R.id.phone_widget_stack, child);
        }
        return stack;
    }

    /** A number as the scene's format asks, in the device's locale, as the app formats it. */
    private static String number(Context context, double value, String format) {
        if (Double.isNaN(value) || Double.isInfinite(value)) {
            return "—";
        }
        Locale locale = Locale.getDefault();
        switch (format != null ? format : "plain") {
            case "percent": {
                NumberFormat percent = NumberFormat.getPercentInstance(locale);
                percent.setMaximumFractionDigits(1);
                return percent.format(value);
            }
            case "currency": {
                // The scene names no currency; the app falls back to US dollars the same way.
                NumberFormat currency = NumberFormat.getCurrencyInstance(locale);
                currency.setCurrency(Currency.getInstance("USD"));
                currency.setMaximumFractionDigits(0);
                return currency.format(value);
            }
            case "compact":
                return CompactDecimalFormat.getInstance(locale, CompactDecimalFormat.CompactStyle.SHORT).format(value);
            case "duration":
                return duration(value);
            case "date":
                return date(context, (long) value, false, false);
            case "date-only":
                return date(context, (long) value, true, false);
            default: {
                NumberFormat plain = NumberFormat.getNumberInstance(locale);
                plain.setMaximumFractionDigits(2);
                return plain.format(value);
            }
        }
    }

    /** Milliseconds as "2d 4h": the two largest units, as the app writes a duration. */
    private static String duration(double value) {
        long rest = Math.abs((long) value);
        List<String> parts = new ArrayList<>();
        for (int i = 0; i < DURATION_SIZES.length && parts.size() < 2; i++) {
            if (rest >= DURATION_SIZES[i]) {
                parts.add(rest / DURATION_SIZES[i] + DURATION_SUFFIXES[i]);
                rest %= DURATION_SIZES[i];
            }
        }
        return (value < 0 ? "-" : "") + (parts.isEmpty() ? "0s" : TextUtils.join(" ", parts));
    }

    /**
     * A date in the device's locale. A calendar day arrives at UTC midnight, so it is read in UTC;
     * any other moment in the device's zone. The year shows only when it is not this year's.
     */
    private static String date(Context context, long at, boolean calendarDay, boolean withTime) {
        int flags = DateUtils.FORMAT_SHOW_DATE | DateUtils.FORMAT_ABBREV_MONTH | (withTime ? DateUtils.FORMAT_SHOW_TIME : 0);
        String zone = calendarDay ? "UTC" : TimeZone.getDefault().getID();
        Formatter formatter = new Formatter(new StringBuilder(), Locale.getDefault());
        return DateUtils.formatDateRange(context, formatter, at, at, flags, zone).toString();
    }

    /** The colour resource a tone names, or 0 for none. */
    private static int tone(String tone) {
        if (tone == null) {
            return 0;
        }
        switch (tone) {
            case "accent":
                return R.color.phone_widget_accent;
            case "positive":
                return R.color.phone_widget_positive;
            case "negative":
                return R.color.phone_widget_negative;
            case "warning":
                return R.color.phone_widget_warning;
            case "neutral":
                return R.color.phone_widget_foreground;
            case "muted":
                return R.color.phone_widget_muted;
            case "series-1":
                return R.color.phone_widget_series_1;
            case "series-2":
                return R.color.phone_widget_series_2;
            case "series-3":
                return R.color.phone_widget_series_3;
            case "series-4":
                return R.color.phone_widget_series_4;
            case "series-5":
                return R.color.phone_widget_series_5;
            default:
                return 0;
        }
    }

    /** Text takes a tone's colour except a series tone, which stays the foreground, as in the app. */
    private static int textTone(String tone) {
        return tone != null && tone.startsWith("series-") ? R.color.phone_widget_foreground : tone(tone);
    }

    /** Colours a view from a colour resource; on Android 12 and later it is resolved where the widget is shown. */
    private static void color(Context context, RemoteViews views, int viewId, String method, int colorRes) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            views.setColor(viewId, method, colorRes);
        } else {
            views.setInt(viewId, method, context.getColor(colorRes));
        }
    }

    private static void show(RemoteViews views, int viewId, String text) {
        boolean shown = text != null && !text.isEmpty();
        views.setTextViewText(viewId, shown ? text : "");
        views.setViewVisibility(viewId, shown ? View.VISIBLE : View.GONE);
    }

    private static void addText(List<String> parts, String text) {
        if (text != null && !text.isEmpty()) {
            parts.add(text);
        }
    }

    /** initiative://open/c/{community}/go/{kind}/{id} for the item a card opens, or Home when it names none. */
    private static Uri itemUri(JSONObject open) {
        if (open == null) {
            return HOME;
        }
        Object community = open.opt("community_id");
        Object id = open.opt("id");
        String kind = PhoneWidgetStore.string(open, "kind");
        if (!(community instanceof Number) || !(id instanceof Number) || kind == null || kind.isEmpty()) {
            return HOME;
        }
        return new Uri.Builder()
            .scheme(HOME.getScheme())
            .authority(HOME.getAuthority())
            .appendPath("c")
            .appendPath(String.valueOf(((Number) community).longValue()))
            .appendPath("go")
            .appendPath(kind.replace('_', '-'))
            .appendPath(String.valueOf(((Number) id).longValue()))
            .build();
    }

    /** Opens this app at an initiative:// link. */
    private static PendingIntent open(Context context, Uri uri) {
        Intent intent = new Intent(Intent.ACTION_VIEW, uri, context, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        return PendingIntent.getActivity(context, 0, intent, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    /** The list's rows fill in the link they open; the template names this app's activity. */
    private static PendingIntent template(Context context) {
        Intent intent = new Intent(Intent.ACTION_VIEW, null, context, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        int mutable = Build.VERSION.SDK_INT >= Build.VERSION_CODES.S ? PendingIntent.FLAG_MUTABLE : 0;
        return PendingIntent.getActivity(context, 0, intent, mutable | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    private static PendingIntent launch(Context context) {
        return PendingIntent.getActivity(context, 0, launchIntent(context), PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    /** Opens the picker for this widget; its id as the request code keeps each widget's own. */
    private static PendingIntent picker(Context context, int widgetId) {
        Intent intent = new Intent(context, PhoneWidgetConfigureActivity.class)
            .putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, widgetId)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        return PendingIntent.getActivity(context, widgetId, intent, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }
}

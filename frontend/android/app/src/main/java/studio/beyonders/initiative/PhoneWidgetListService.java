package studio.beyonders.initiative;

import android.appwidget.AppWidgetManager;
import android.content.Context;
import android.content.Intent;
import android.widget.RemoteViews;
import android.widget.RemoteViewsService;
import org.json.JSONArray;
import org.json.JSONObject;

/** The rows of a widget whose scene is a list, read from the scene the widget last drew. */
public class PhoneWidgetListService extends RemoteViewsService {

    @Override
    public RemoteViewsFactory onGetViewFactory(Intent intent) {
        return new Rows(getApplicationContext(), intent.getIntExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, AppWidgetManager.INVALID_APPWIDGET_ID));
    }

    private static final class Rows implements RemoteViewsFactory {

        private final Context context;
        private final int widgetId;
        private JSONArray cards = new JSONArray();
        /** How many the server holds beyond the cards it sent. */
        private int more;

        Rows(Context context, int widgetId) {
            this.context = context;
            this.widgetId = widgetId;
        }

        @Override
        public void onCreate() {
            load();
        }

        @Override
        public void onDataSetChanged() {
            load();
        }

        private void load() {
            JSONObject scene = new PhoneWidgetStore(context).scene(widgetId);
            JSONArray items = scene != null && "list".equals(scene.optString("kind")) ? scene.optJSONArray("items") : null;
            cards = items != null ? items : new JSONArray();
            more = scene != null ? Math.max(0, scene.optInt("total", cards.length()) - cards.length()) : 0;
        }

        @Override
        public void onDestroy() {}

        @Override
        public int getCount() {
            return cards.length() + (more > 0 ? 1 : 0);
        }

        @Override
        public RemoteViews getViewAt(int position) {
            if (position < cards.length()) {
                JSONObject card = cards.optJSONObject(position);
                return PhoneWidgetViews.card(context, card != null ? card : new JSONObject());
            }
            return PhoneWidgetViews.more(context, more);
        }

        @Override
        public RemoteViews getLoadingView() {
            return null;
        }

        @Override
        public int getViewTypeCount() {
            return 2;
        }

        @Override
        public long getItemId(int position) {
            return position;
        }

        @Override
        public boolean hasStableIds() {
            return false;
        }
    }
}

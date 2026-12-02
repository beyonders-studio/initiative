package studio.beyonders.initiative;

import android.appwidget.AppWidgetManager;
import android.content.Intent;
import android.os.Bundle;
import android.view.View;
import android.widget.ArrayAdapter;
import android.widget.Button;
import android.widget.ListView;
import android.widget.TextView;
import androidx.appcompat.app.AppCompatActivity;
import java.util.ArrayList;
import java.util.List;

/**
 * Chooses which Home widget a placed widget shows: when it is placed, from a long press on
 * Android 12 and later, and from a tap on a widget that has none or lost its own. Until the app
 * has handed over the person's Home widgets and a key, it says to open the app instead, as the
 * widget does, and the widget stays placed.
 */
public class PhoneWidgetConfigureActivity extends AppCompatActivity {

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        int widgetId = getIntent().getIntExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, AppWidgetManager.INVALID_APPWIDGET_ID);
        if (!PhoneWidgetProvider.isOurs(this, widgetId)) {
            finish();
            return;
        }
        Intent placed = new Intent().putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, widgetId);
        setContentView(R.layout.phone_widget_picker);
        TextView heading = findViewById(R.id.phone_widget_picker_heading);

        PhoneWidgetStore store = new PhoneWidgetStore(this);
        List<PhoneWidgetStore.Entry> entries = store.entries();
        if (store.key() == null || entries.isEmpty()) {
            setResult(RESULT_OK, placed);
            PhoneWidgetProvider.refresh(this, new int[] { widgetId });
            heading.setText(store.signedOut() ? R.string.phone_widget_sign_in : R.string.phone_widget_set_up);
            Button open = findViewById(R.id.phone_widget_picker_open);
            open.setVisibility(View.VISIBLE);
            open.setOnClickListener(view -> {
                startActivity(PhoneWidgetViews.launchIntent(this));
                finish();
            });
            return;
        }

        heading.setText(R.string.phone_widget_choose);
        List<String> labels = new ArrayList<>();
        for (PhoneWidgetStore.Entry entry : entries) {
            labels.add(getString(R.string.phone_widget_entry, entry.title, entry.viewName));
        }
        ListView list = findViewById(R.id.phone_widget_picker_list);
        list.setVisibility(View.VISIBLE);
        list.setAdapter(new ArrayAdapter<>(this, android.R.layout.simple_list_item_1, labels));
        list.setOnItemClickListener((parent, view, position, id) -> {
            store.choose(widgetId, entries.get(position));
            PhoneWidgetProvider.refresh(this, new int[] { widgetId });
            setResult(RESULT_OK, placed);
            finish();
        });
    }
}

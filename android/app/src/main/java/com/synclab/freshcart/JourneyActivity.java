package com.synclab.freshcart;

import android.app.Activity;
import android.os.Bundle;
import android.os.SystemClock;
import android.util.Log;
import android.view.Gravity;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.io.IOException;
import java.util.UUID;
import java.util.concurrent.TimeUnit;
import okhttp3.*;
import org.json.JSONObject;

/** Synthetic multi-request checkout journey, isolated from the original acceptance fixture. */
public final class JourneyActivity extends Activity {
    private final OkHttpClient http = new OkHttpClient.Builder()
        .retryOnConnectionFailure(false).followRedirects(false)
        .callTimeout(5, TimeUnit.SECONDS).build();
    private String runId;
    private TextView status;
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        runId = getIntent().getStringExtra("run_id");
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setGravity(Gravity.CENTER);
        TextView title = new TextView(this);
        title.setText("FreshCart · three-step journey");
        title.setTextSize(24);
        Button button = new Button(this);
        button.setText("Place order");
        status = new TextView(this);
        status.setText("Ready");
        status.setTextSize(20);
        layout.addView(title); layout.addView(button); layout.addView(status);
        setContentView(layout);
        button.setOnClickListener(v -> {
            button.setEnabled(false);
            status.setText("Submitting");
            new Thread(() -> {
                boolean ok = perform("/cart", true) &&
                    perform("/orders", BuildConfig.STABLE_KEY) &&
                    perform("/receipts", true);
                runOnUiThread(() -> status.setText(ok ? "Order confirmed" : "Order not confirmed"));
            }).start();
        });
    }
    private void event(String path, String kind, int n, String key, String detail) {
        try {
            JSONObject json = new JSONObject();
            json.put("run_id", runId); json.put("path", path); json.put("kind", kind);
            json.put("number", n); json.put("key", key); json.put("detail", detail);
            json.put("device_elapsed_ns", SystemClock.elapsedRealtimeNanos());
            Log.i("SyncLabJourney", json.toString());
        } catch (Exception e) { Log.e("SyncLabJourney", "event error", e); }
    }
    private boolean perform(String path, boolean reuse) {
        String stable = UUID.randomUUID().toString();
        for (int n=1; n<=2; ++n) {
            String key = (reuse || n==1) ? stable : UUID.randomUUID().toString();
            event(path, "attempt", n, key, "explicit app attempt");
            try {
                JSONObject body = new JSONObject(); body.put("purchase_intent", runId);
                Request req = new Request.Builder().url("http://10.0.2.2:" + BuildConfig.PROXY_PORT + path)
                    .header("Idempotency-Key", key)
                    .post(RequestBody.create(body.toString(), MediaType.get("application/json"))).build();
                try (Response response = http.newCall(req).execute()) {
                    if (response.body()!=null) response.body().string();
                    event(path, "response_received", n, key, Integer.toString(response.code()));
                    return response.isSuccessful();
                }
            } catch (IOException ex) { event(path, "transport_error", n, key, ex.getClass().getSimpleName()); }
            catch (Exception ex) { event(path, "unexpected_error", n, key, ex.getClass().getSimpleName()); return false; }
        }
        return false;
    }
}


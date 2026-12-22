package com.synclab.freshcart;

import android.app.Activity;
import android.os.Bundle;
import android.os.SystemClock;
import android.graphics.Color;
import android.util.Log;
import android.view.Gravity;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;
import java.io.IOException;
import java.util.UUID;
import java.util.concurrent.TimeUnit;
import okhttp3.MediaType;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.RequestBody;
import okhttp3.Response;
import org.json.JSONObject;

public final class MainActivity extends Activity {
    private static final String TAG = "SyncLabCheckout";
    private static final String ENDPOINT = "http://10.0.2.2:" + BuildConfig.PROXY_PORT + "/orders";
    private final OkHttpClient http = new OkHttpClient.Builder()
            .retryOnConnectionFailure(false)
            .followRedirects(false)
            .followSslRedirects(false)
            .callTimeout(5, TimeUnit.SECONDS)
            .build();
    private TextView status;
    private Button checkout;
    private String runId;
    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        runId = getIntent().getStringExtra("run_id");
        if (runId == null) runId = UUID.randomUUID().toString();
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setGravity(Gravity.CENTER);
        layout.setPadding(30, 70, 30, 30);
        layout.setBackgroundColor(Color.rgb(247, 249, 246));
        TextView title = new TextView(this);
        title.setText("FreshCart · SyncLab");
        title.setTextSize(24);
        TextView item = new TextView(this);
        item.setText("Test checkout — synthetic order only");
        item.setTextSize(18);
        checkout = new Button(this);
        checkout.setText("Place order");
        status = new TextView(this);
        status.setText("Ready");
        status.setTextSize(20);
        layout.addView(title);
        layout.addView(item);
        layout.addView(checkout);
        layout.addView(status);
        setContentView(layout);
        checkout.setOnClickListener(view -> {
            checkout.setEnabled(false);
            status.setText("Submitting");
            new Thread(this::placeOrder, "checkout-worker").start();
        });
    }

    private void event(String kind, int n, String key, String detail) {
        try {
            JSONObject json = new JSONObject();
            json.put("run_id", runId);
            json.put("kind", kind);
            json.put("number", n);
            json.put("key", key);
            json.put("detail", detail);
            json.put("device_elapsed_ns", SystemClock.elapsedRealtimeNanos());
            Log.i(TAG, json.toString());
        } catch (Exception e) {
            Log.e(TAG, "unable to log test event", e);
        }
    }
    private void placeOrder() {
        String stableKey = UUID.randomUUID().toString();
        // A single logical purchase intent. Only key generation differs across flavours.
        for (int n = 1; n <= 2; n++) {
            String key = (BuildConfig.STABLE_KEY || n == 1) ? stableKey : UUID.randomUUID().toString();
            event("attempt", n, key, "app retry policy");
            try {
                JSONObject body = new JSONObject();
                body.put("purchase_intent", runId);
                Request req = new Request.Builder()
                    .url(ENDPOINT)
                    .header("Idempotency-Key", key)
                    .post(RequestBody.create(body.toString(), MediaType.get("application/json")))
                    .build();
                try (Response response = http.newCall(req).execute()) {
                    if (response.body() != null) response.body().string();
                    event("response_received", n, key, Integer.toString(response.code()));
                    if (response.isSuccessful()) {
                        runOnUiThread(() -> status.setText("Order confirmed"));
                        return;
                    }
                    break;
                }
            } catch (IOException transportFailure) {
                event("transport_error", n, key, transportFailure.getClass().getSimpleName());
            } catch (Exception unexpected) {
                event("unexpected_error", n, key, unexpected.getClass().getSimpleName());
                break;
            }
        }
        runOnUiThread(() -> status.setText("Order not confirmed"));
    }
}

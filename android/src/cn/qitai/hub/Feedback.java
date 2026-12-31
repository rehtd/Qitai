package cn.qitai.hub;

import android.app.AlertDialog;
import android.content.Context;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Build;
import java.io.OutputStream;
import java.io.InputStream;
import java.net.CookieHandler;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONException;
import org.json.JSONObject;

final class Feedback {
    private static final String SITE = "https://feedback.rehtd.top/";
    private static final ExecutorService WORKER = Executors.newSingleThreadExecutor();

    static void open(Screen owner) { owner.external(Uri.parse(SITE)); }

    // Only the foreground manager may invoke either fixed action. A WebView
    // without a verified gesture must show a native prompt before leaving.
    static void navigate(Screen owner, Uri target, boolean gesture) {
        if ("qitai://feedback-stats".equals(target.toString())) settings(owner);
        else if ("qitai://feedback".equals(target.toString())) {
            if (gesture) open(owner);
            else new AlertDialog.Builder(owner).setTitle("在系统浏览器打开反馈页？")
                    .setMessage(SITE).setNegativeButton("取消", null)
                    .setPositiveButton("打开", (d,w) -> open(owner)).show();
        }
    }

    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences("qitai-feedback-v1", Context.MODE_PRIVATE);
    }

    private static UsageEvents read(SharedPreferences store) {
        return new UsageEvents(store.getString("usage", "{}"));
    }

    private static void save(SharedPreferences store, UsageEvents state) {
        store.edit().putString("usage", state.toString()).apply();
    }

    private static boolean send(boolean deletion, JSONObject body) {
        HttpsURLConnection connection = null;
        try {
            // Never inherit global cookies or use the WebView, project or paired PC transport.
            if (CookieHandler.getDefault() != null) return false;
            URL url = new URL(SITE + (deletion ? "v1/forget" : "v1/event"));
            connection = (HttpsURLConnection)url.openConnection();
            connection.setInstanceFollowRedirects(false);
            connection.setUseCaches(false);
            connection.setConnectTimeout(3500);
            connection.setReadTimeout(3500);
            connection.setRequestMethod("POST");
            connection.setRequestProperty("Content-Type", "application/json");
            connection.setRequestProperty("User-Agent", "Qitai");
            connection.setDoOutput(true);
            byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
            connection.setFixedLengthStreamingMode(bytes.length);
            try (OutputStream out = connection.getOutputStream()) { out.write(bytes); }
            int code = connection.getResponseCode();
            if (code != 200) return false;
            try (InputStream in = connection.getInputStream()) {
                return UsageEvents.acknowledged(connection.getContentType(), in);
            }
        } catch (Exception unavailable) {
            return false;
        } finally {
            if (connection != null) connection.disconnect();
        }
    }

    // State changes run on the main thread. A queued request re-checks consent
    // and client identity right before dispatch, including across disable/re-enable.
    static void record(Context context, String event) {
        SharedPreferences store = prefs(context);
        UsageEvents state = read(store);
        if (!state.enabled()) return;
        try {
            String os = Build.VERSION.RELEASE.split("\\.", 2)[0];
            JSONObject body = state.reserve(event, os, System.currentTimeMillis());
            if (body == null) return;
            save(store, state);
            WORKER.execute(() -> {
                if (read(store).current(body.optString("client"))) send(false, body);
            });
        } catch (JSONException ignored) {}
    }

    private static void forget(Screen owner, SharedPreferences store, JSONObject body) {
        WORKER.execute(() -> {
            boolean done = send(true, body);
            owner.runOnUiThread(() -> {
                UsageEvents state = read(store);
                if (done) {
                    state.clearPending(body.optString("client"));
                    save(store, state);
                }
                if (!owner.isFinishing() && !owner.isDestroyed())
                    owner.toast(done ? "已删除当前随机标识的统计" : "统计已关闭，删除未确认。可在「匿名统计」重试。");
            });
        });
    }

    private static void change(Screen owner, boolean enable, boolean delete) {
        SharedPreferences store = prefs(owner);
        UsageEvents state = read(store);
        try {
            if (enable) state.enable(System.currentTimeMillis());
            else state.disable(delete);
            save(store, state);
            if (enable) record(owner, "launch");
            if (delete && state.pending() != null) forget(owner, store, state.pending());
            owner.toast(enable ? "已开启匿名统计" : "已关闭匿名统计");
        } catch (JSONException | IllegalStateException ignored) { owner.toast("请重新打开匿名统计设置。"); }
    }

    static void settings(Screen owner) {
        SharedPreferences store = prefs(owner);
        UsageEvents state = read(store);
        JSONObject pending;
        try { pending = state.pending(); }
        catch (JSONException ignored) { owner.toast("暂时无法读取统计设置。"); return; }
        AlertDialog.Builder dialog = new AlertDialog.Builder(owner).setNegativeButton("取消", null);
        if (pending != null) {
            dialog.setTitle("匿名统计已关闭").setMessage("删除尚未确认。重试只向 feedback.rehtd.top 提交原随机标识。"
                    + "放弃后将清除本机标识，无法再次请求删除该标识的数据。")
                    .setPositiveButton("重试删除", (d,w) -> forget(owner, store, pending))
                    .setNeutralButton("放弃重试", (d,w) -> {
                        UsageEvents latest = read(store);
                        latest.clearPending(pending.optString("client"));
                        save(store, latest);
                    }).show();
            return;
        }
        dialog.setTitle(state.enabled() ? "匿名统计已开启" : "匿名统计默认关闭")
                .setMessage("仅在你同意后，向 feedback.rehtd.top 发送启动、跨日回访、配对成功或失败、添加链接、打开项目等事件，"
                        + "以及 Android 主版本、栖台版本和独立随机标识。每类每天最多一次，标识最多使用 30 天。\n\n"
                        + "不发送项目内容、地址、配对信息、设备标识或日志。关闭不影响功能。"
                        + "「仅关闭」会丢弃当前标识，之后无法请求删除。「关闭并删除」仅删除当前标识的统计，已轮换的标识按期清理。");
        if (state.enabled()) dialog.setPositiveButton("关闭并删除", (d,w) -> change(owner, false, true))
                .setNeutralButton("仅关闭", (d,w) -> change(owner, false, false));
        else dialog.setPositiveButton("同意并开启", (d,w) -> change(owner, true, false));
        dialog.show();
    }
}

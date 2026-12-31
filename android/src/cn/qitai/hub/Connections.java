package cn.qitai.hub;

import android.app.AlertDialog;
import android.content.SharedPreferences;
import android.net.ConnectivityManager;
import android.net.NetworkCapabilities;
import android.net.Uri;
import android.os.SystemClock;
import java.io.IOException;
import java.util.List;
import java.util.function.Consumer;
import org.json.JSONObject;

/** UI lifecycle and authentication boundaries for native diagnostics. Work stays off the UI thread. */
final class Connections {
    private final MainActivity owner;
    private final SharedPreferences prefs;
    private final Runnable reopen, pair;
    private AlertDialog dialog;
    private volatile int generation;
    private long lastRecovery = -60000;

    Connections(MainActivity owner, Runnable reopen, Runnable pair) {
        this.owner = owner;
        this.prefs = HubApi.prefs(owner);
        this.reopen = reopen;
        this.pair = pair;
    }

    void reset() {
        ++generation;
        if (dialog != null) dialog.dismiss();
        dialog = null;
    }

    private void show(AlertDialog.Builder builder) {
        if (dialog != null) dialog.dismiss();
        dialog = builder.setOnCancelListener(d -> reset()).show();
    }

    private boolean active(int attempt) {
        return attempt == generation && !owner.isFinishing() && !owner.isDestroyed();
    }

    private void post(int attempt, Runnable update) {
        owner.runOnUiThread(() -> { if (active(attempt)) update.run(); });
    }

    private void start(String status, Consumer<Integer> work) {
        reset();
        int attempt = generation;
        if (status != null) show(new AlertDialog.Builder(owner).setTitle("栖台").setMessage(status)
                .setNegativeButton("取消", (d,w) -> reset()));
        new Thread(() -> work.accept(attempt), "qitai-connection").start();
    }

    private String base() { return prefs.getString("base", ""); }
    String previousAddress() {
        if (!prefs.contains("token")) return "";
        return ConnectionHints.alternate(base(), prefs.getString("previousBase", ""));
    }

    /** Called only after a signed, authenticated response. Commit both addresses atomically. */
    SharedPreferences.Editor authorizedAddress(String target) {
        String previous = prefs.contains("token") ? ConnectionHints.alternate(target, base()) : "";
        if (target.equals(base())) previous = previousAddress();
        SharedPreferences.Editor edit = prefs.edit().putString("base", target);
        return previous.isEmpty() ? edit.remove("previousBase") : edit.putString("previousBase", previous);
    }

    private String pinned() {
        return BuildInfo.UNIVERSAL ? prefs.getString("serverKey", "") : BuildInfo.UPDATE_KEY;
    }

    private String network() {
        try {
            ConnectivityManager manager = owner.getSystemService(ConnectivityManager.class);
            NetworkCapabilities caps = manager.getNetworkCapabilities(manager.getActiveNetwork());
            if (caps == null) return "手机当前未检测到可用网络";
            if (caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) return "已连接 VPN，请确认电脑和手机的 Tailscale 互通";
            if (caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) return "已连接 Wi-Fi，请确认手机和电脑在同一局域网";
            if (caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) return "正在使用移动网络，外出推荐两端连接 Tailscale";
        } catch (RuntimeException ignored) {}
        return "外出推荐两端连接 Tailscale";
    }

    private void problem(String address, Exception error) {
        String reason;
        if (error instanceof HubApi.Unpaired) reason = "电脑已撤销设备授权，请生成新配对码后重新配对。";
        else if (error instanceof IOException && error.getMessage() != null
                && error.getMessage().matches("(?s).*[\\u4e00-\\u9fff].*")) reason = error.getMessage();
        else reason = "无法核对电脑身份，请确认电脑开机、栖台正在运行且已开启手机访问。";
        android.widget.Button feedback=owner.action("意见反馈",false);
        feedback.setOnClickListener(v -> Feedback.open(owner));
        show(new AlertDialog.Builder(owner).setTitle("连接诊断")
                .setView(feedback)
                .setMessage(address.replace("http://", "") + "\n" + network() + "。\n\n" + reason
                        + "\n\n电脑地址变化时可重新查找。异地使用时请手动输入电脑端所选的 Tailscale 地址。")
                .setNegativeButton("关闭", null)
                .setNeutralButton("查找电脑", (d,w) -> find(this::diagnose))
                .setPositiveButton("地址与配对", (d,w) -> pair.run()));
    }

    void find(Consumer<String> chosen) {
        start("正在查找同一局域网中开启了手机访问的电脑…", attempt -> {
            List<String> choices;
            try { choices = LanDiscovery.find(owner); }
            catch (RuntimeException unavailable) { choices = java.util.Collections.emptyList(); }
            String[] addresses = new String[choices.size()];
            for (int i = 0; i < addresses.length; i++) addresses[i] = choices.get(i).substring(7);
            post(attempt, () -> {
                AlertDialog.Builder menu = new AlertDialog.Builder(owner).setNegativeButton("关闭", null);
                if (addresses.length == 0) {
                    menu.setTitle("未发现电脑").setMessage(network() + "。\n\n请在电脑端开启局域网访问。"
                            + "访客 Wi-Fi、路由器隔离或防火墙可能阻止自动发现，可直接扫码或输入地址。"
                            + "Tailscale 地址需手动输入。");
                } else {
                    menu.setTitle("选择电脑地址").setItems(addresses, (d,w) -> chosen.accept(addresses[w]));
                }
                show(menu);
            });
        });
    }

    void diagnose() { diagnose(base()); }

    void diagnose(String address) {
        start("正在核对电脑地址和签名…", attempt -> {
            try {
                HubApi candidate = new HubApi(address, "");
                PairingIdentity proof = candidate.probe(pinned());
                if (!candidate.base.equals(base())) {
                    post(attempt, () -> confirm(candidate.base, proof));
                    return;
                }
                authorize(attempt, candidate.base, proof);
            } catch (Exception error) {
                post(attempt, () -> problem(address, error));
            }
        });
    }

    /** Triggered by a failed foreground library refresh. Discovery never transmits a device token. */
    void recover() {
        long now = SystemClock.elapsedRealtime();
        if (now - lastRecovery < 60000 || (dialog != null && dialog.isShowing())
                || pinned().isEmpty() || !prefs.contains("token")) return;
        lastRecovery = now;
        start(null, attempt -> {
            try {
                new HubApi(base(), "").probe(pinned());
                return; // The ordinary web retry owns the current address.
            } catch (Exception unavailable) {}
            if (attempt != generation) return;
            // Only previously unknown LAN addresses require explicit confirmation.
            String prior = previousAddress();
            try { Routes.resolve(prefs); return; }
            catch (HubApi.Unpaired revoked) { return; }
            catch (IOException unavailable) {}
            try {
                for (String target : LanDiscovery.find(owner)) {
                    if (attempt != generation) return;
                    if (!target.equals(base()) && !target.equals(prior) && offer(attempt, target)) return;
                }
            } catch (RuntimeException ignored) {}
        });
    }

    private boolean offer(int attempt, String target) {
        try {
            HubApi candidate = new HubApi(target, "");
            PairingIdentity proof = candidate.probe(pinned());
            post(attempt, () -> confirm(candidate.base, proof));
            return true;
        } catch (Exception unavailable) { return false; }
    }

    private void confirm(String target, PairingIdentity proof) {
        show(new AlertDialog.Builder(owner).setTitle("找到原来配对的电脑")
                .setMessage(base().substring(7) + " → " + target.substring(7) + "\n电脑指纹  "
                        + proof.fingerprint + "\n\n请确认电脑端显示的新地址。切换后保留离线副本，"
                        + "手动确认后将只使用此地址，可在设置中重新开启自动选择。")
                .setNegativeButton("暂不切换", (d,w) -> reset())
                .setPositiveButton("确认切换", (d,w) -> start("正在验证设备授权…", attempt -> {
                    try {
                        // Recheck in case the user left the dialog open and networks changed.
                        PairingIdentity fresh = new HubApi(target, "").probe(pinned());
                        authorize(attempt, target, fresh);
                    } catch (Exception error) {
                        post(attempt, () -> problem(target, error));
                    }
                })));
    }

    private void authorize(int attempt, String target, PairingIdentity proof) throws Exception {
        if (generation != attempt || !proof.encoded.equals(pinned())) return;
        String token = prefs.getString("token", "");
        if (token.isEmpty()) throw new HubApi.Unpaired();
        new HubApi(target, token).validatePair(proof);
        post(attempt, () -> {
            if (!proof.encoded.equals(pinned()) || !token.equals(prefs.getString("token", ""))) return;
            if (!target.equals(base())) {
                Routes.setMode(prefs,"manual");
                authorizedAddress(target).apply();
                owner.toast("已切换电脑地址，设备授权有效。");
                reopen.run();
            } else show(new AlertDialog.Builder(owner).setTitle("电脑已连接")
                    .setMessage(network() + "。\n\n" + target.substring(7) + "\n电脑签名和设备授权均已通过。\n"
                            + proof.fingerprint)
                    .setNegativeButton("关闭", null).setPositiveButton("刷新项目库", (d,w) -> reopen.run()));
        });
    }

    void checkUpdate() {
        if (!BuildInfo.UNIVERSAL) return;
        start("正在通过已配对电脑检查安卓版 APK…", attempt -> {
            try {
                HubApi verified = Routes.resolve(prefs, true);
                String address = verified.base;
                if (attempt != generation) return;
                JSONObject result = verified.checkUpdate();
                post(attempt, () -> version(address, result));
            } catch (Exception error) {
                post(attempt, () -> problem(base(), error));
            }
        });
    }

    private void version(String address, JSONObject result) {
        String current = BuildInfo.UNIVERSAL_VERSION;
        String version = result.optString("version", "");
        String source = result.optString("source", "");
        String url = result.optString("url", "");
        String digest = result.optString("sha256", "");
        AlertDialog.Builder menu = new AlertDialog.Builder(owner).setTitle("安卓 APK · " + current)
                .setNegativeButton("关闭", null);
        boolean newer = ConnectionHints.newer(version, current);
        if (newer && ConnectionHints.download(address, source, url, version)
                && digest.matches("[0-9a-fA-F]{64}")) {
            menu.setMessage("发现新版 " + version + "\n" + url
                    + "\n\nSHA-256\n" + digest
                    + "\n\n仅从可信来源覆盖安装。同一签名可保留原数据，请勿卸载旧版。")
                    .setPositiveButton("浏览器打开", (d,w) -> owner.external(Uri.parse(url)));
        } else if (newer) {
            menu.setMessage("发现新版 " + version + "，暂时没有可用下载地址，请检查电脑端的更新设置。");
        } else if (current.equals(version) || ConnectionHints.newer(current, version)) {
            menu.setMessage(result.optString("message", "").startsWith("在线检查失败")
                    ? "在线检查失败。电脑本地暂无更高版本，请稍后重试。"
                    : "当前更新来源暂无更高版本。");
        } else menu.setMessage("暂时无法确定最新版本，请检查电脑端的更新设置。");
        show(menu);
    }
}

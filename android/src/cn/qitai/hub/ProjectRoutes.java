package cn.qitai.hub;

import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.webkit.CookieManager;
import android.webkit.WebView;
import android.widget.TextView;
import java.io.IOException;
import java.lang.ref.WeakReference;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Keeps one visible project attached to its authenticated hub as routes change. */
final class ProjectRoutes {
    // MainActivity's existing default-network callback runs on the main
    // looper even while its project activity covers it. Share that signal.
    private static WeakReference<ProjectRoutes> visible = new WeakReference<>(null);

    static void networkChanged() {
        ProjectRoutes project = visible.get();
        if (project == null || !project.foreground || project.closed) return;
        project.cancelAttempt();
        project.main.removeCallbacks(project.poll);
        project.main.postDelayed(project.poll,350);
    }

    private final Set<String> projectHosts = ConcurrentHashMap.newKeySet();
    private final ProjectActivity activity;
    private final WebView page;
    private final TextView title, refresh;
    private final SharedPreferences prefs;
    private final String pin, token;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final Runnable poll = () -> check(false);
    private volatile ProjectState active;
    private volatile boolean closed;
    private boolean checking, foreground, loaded, deferred, failed;
    private ProjectTransfer transfer;
    private int serial;
    private long lastFailure;

    ProjectRoutes(ProjectActivity activity, WebView page, TextView title, TextView refresh,
                  String manager, Uri initial) throws IOException {
        this.activity = activity;
        this.page = page;
        this.title = title;
        this.refresh = refresh;
        prefs = HubApi.prefs(activity);
        token = prefs.getString("token","");
        pin = BuildInfo.UNIVERSAL ? prefs.getString("serverKey","") : BuildInfo.UPDATE_KEY;
        active = ProjectState.parse(HubApi.origin(manager),initial.toString(),pin);
        projectHosts.add(host());
        refresh.setOnClickListener(v -> check(true));
        if (current(active)) activate(active,initial.toString());
    }

    private boolean current(ProjectState target) {
        return !closed && !token.isEmpty() && token.equals(prefs.getString("token",""))
            && pin.equals(BuildInfo.UNIVERSAL ? prefs.getString("serverKey","") : BuildInfo.UPDATE_KEY)
            && Routes.trusted(prefs,target.manager);
    }

    // The previous address can be reassigned on another LAN. Never send a
    // stale project request there after the signed route is no longer trusted.
    boolean allow(Uri dest) {
        ProjectState state = active;
        if (!"http".equals(dest.getScheme()) && !"https".equals(dest.getScheme())) return true;
        String host = dest.getHost();
        if (host == null || !projectHosts.contains(host)) return true;
        return host.equals(Uri.parse(state.origin).getHost()) && current(state)
                && !Uri.parse(state.manager).getAuthority().equals(dest.getAuthority());
    }

    boolean ownsOrigin(String origin) {
        ProjectState state=active;
        return state.origin.equals(origin) && current(state);
    }

    String host() { return Uri.parse(active.origin).getHost(); }
    String manager() { return Uri.parse(active.manager).getAuthority(); }

    private String oldOrigin(ProjectState next) {
        String known = prefs.getString(next.key,"");
        if (!known.isEmpty()) return next.previous(known);
        // Older APKs retained the original offline hostname. For an online-only
        // project require the matching pre-upgrade project grant on that host.
        if ("static".equals(next.kind)) {
            String offline = prefs.getString("offlineHost." + next.id,"");
            if (!offline.isEmpty()) {
                try (OfflineStore.Snapshot copy = OfflineSync.get(activity).store.open(next.id)) {
                    if (copy.port != next.port) return "";
                    return next.previous("http://" + offline + ":" + next.port);
                } catch (IOException absent) { /* Online-only project. Check its old grant below. */ }
            }
        }
        String previous = prefs.getString("previousBase","");
        String prior = next.previous("http://" + Uri.parse(previous).getHost() + ":" + next.port);
        if (!prior.isEmpty()) {
            String cookies = CookieManager.getInstance().getCookie(prior + "/");
            if (cookies != null) {
                for (String field : cookies.split(";")) {
                    if (field.trim().startsWith("qitai_" + next.id + "=")) return prior;
                }
            }
        }
        return "";
    }

    private void activate(ProjectState next, String link) {
        if (!current(next) || !active.matches(next)) return;
        String previous = oldOrigin(next);
        int attempt = ++serial;
        transfer = new ProjectTransfer(activity,prefs,next,previous,
                () -> attempt == serial && current(next), copied -> {
            if (attempt != serial) return;
            transfer = null;
            if (!current(next)) return;
            if (!copied) {
                activity.toast("两条线路的本地记录已分别保留。请核对当前项目进度。");
            }
            SharedPreferences.Editor edit = prefs.edit().putString(next.key,next.origin);
            if (copied && "static".equals(next.kind)) {
                edit.putString("offlineHost." + next.id, Uri.parse(next.origin).getHost());
            }
            edit.apply();
            projectHosts.add(Uri.parse(next.origin).getHost());
            if (!previous.isEmpty()) projectHosts.add(Uri.parse(previous).getHost());
            active = next;
            loaded = true;
            failed = deferred = false;
            refresh.setText("  刷新  ");
            title.setText("正在打开…");
            // Always enter via a newly issued, single-use GET URL. Never replay
            // a POST, an OAuth callback, or query parameters from the old page.
            page.loadUrl(link);
        });
        transfer.start();
    }

    void resume() {
        foreground = true;
        visible = new WeakReference<>(this);
        main.removeCallbacks(poll);
        main.postDelayed(poll,loaded && !failed && current(active) ? 12000 : 0);
    }

    void pause() {
        foreground = false;
        if (visible.get() == this) visible.clear();
        main.removeCallbacks(poll);
        cancelAttempt();
    }

    private void cancelAttempt() {
        serial++;
        checking = false;
        if (transfer != null) { transfer.close(); transfer = null; }
    }

    void close() {
        closed = true;
        pause();
        worker.shutdownNow();
    }

    void failed(Uri dest) {
        if (closed || !dest.toString().startsWith(active.origin + "/")) return;
        failed = true;
        title.setText("正在重新连接…");
        main.removeCallbacks(poll);
        if (foreground) {
            long now = android.os.SystemClock.elapsedRealtime();
            long delay = lastFailure == 0 ? 1000 : Math.max(1000, lastFailure + 12000 - now);
            lastFailure = now;
            main.postDelayed(poll,delay);
        }
    }

    private void check(boolean force) {
        if (!foreground || closed) return;
        main.removeCallbacks(poll);
        main.postDelayed(poll,12000);
        if (checking || transfer != null || !token.equals(prefs.getString("token",""))) return;
        if (force && !deferred && !failed && loaded && current(active)) {
            page.reload();
            return;
        }
        int attempt = ++serial;
        checking = true;
        boolean needsPage = !loaded || failed || force;
        ProjectState prior = active;
        worker.execute(() -> {
            try {
                HubApi route = Routes.resolve(prefs);
                if (!token.equals(route.token)) throw new IOException();
                if (!needsPage && prior.manager.equals(route.base)) {
                    main.post(() -> {
                        if (attempt != serial) return;
                        checking = false;
                        if (deferred) {
                            deferred = false;
                            refresh.setText("  刷新  ");
                            title.setText("已连接");
                        }
                    });
                    return;
                }
                // Do not keep opening a backend while a user is editing a form.
                main.post(() -> {
                    if (attempt != serial) return;
                    if (needsPage) { reopen(route,attempt,null); return; }
                    String url = page.getUrl();
                    if (url == null || !url.startsWith(prior.origin + "/")) { defer(); return; }
                    page.evaluateJavascript(CAN_REOPEN, clean -> {
                        if (attempt != serial) return;
                        if ("true".equals(clean) && url.equals(page.getUrl())) reopen(route,attempt,url);
                        else defer();
                    });
                });
            } catch (Exception missing) { disconnected(attempt); }
        });
    }

    private static final String CAN_REOPEN =
        "(()=>{try{return document.readyState==='complete' && " +
        "!document.querySelector('[contenteditable]:not([contenteditable=false])') && " +
        "![...document.querySelectorAll('audio,video')].some(e=>!e.paused) && " +
        "![...document.querySelectorAll('input,textarea,select')].some(e=>" +
        "e===document.activeElement || (e.tagName==='SELECT'?" +
        "(e.multiple||[...e.options].some(o=>o.defaultSelected)?[...e.options].some(o=>o.selected!==o.defaultSelected):" +
        "e.selectedIndex!==[...e.options].findIndex(o=>!o.disabled)):" +
        "/^(checkbox|radio)$/.test(e.type)?e.checked!==e.defaultChecked:e.value!==e.defaultValue));}" +
        "catch(e){return false;}})()";

    private void defer() {
        checking = false;
        deferred = true;
        title.setText("线路已切换 · 保存后重连");
        refresh.setText("  重连  ");
    }

    private void reopen(HubApi route, int attempt, String protectedUrl) {
        String anchor = page.getUrl() == null ? null : Uri.parse(page.getUrl()).getEncodedFragment();
        worker.execute(() -> {
            try {
                if (!Routes.trusted(prefs,route.base) || !token.equals(route.token)) throw new IOException();
                String url = route.open(active.id).getString("url");
                ProjectState target = ProjectState.parse(route.base,url,pin);
                if (!active.matches(target)) throw new IOException();
                // Hash routers can resume a non-sensitive local route. Do not
                // carry a query or arbitrary fragment into a different host.
                String link = anchor != null && anchor.matches("/[a-zA-Z0-9_./-]{0,256}") ? url + "#" + anchor : url;
                main.post(() -> {
                    if (attempt != serial) return;
                    // A slow backend can take seconds to start. Check again in
                    // case the user began typing or navigated in the meantime.
                    if (protectedUrl == null) {
                        checking = false;
                        activate(target,link);
                        return;
                    }
                    page.evaluateJavascript(CAN_REOPEN, clean -> {
                        if (attempt != serial) return;
                        checking = false;
                        if ("true".equals(clean) && protectedUrl.equals(page.getUrl())) activate(target,link);
                        else defer();
                    });
                });
            } catch (Exception failure) { disconnected(attempt); }
        });
    }

    private void disconnected(int attempt) {
        main.post(() -> {
            if (attempt != serial) return;
            checking = false;
            if (!loaded || failed) {
                title.setText("电脑暂不可用 · 自动重试中");
                refresh.setText("  重试  ");
            }
        });
    }
}

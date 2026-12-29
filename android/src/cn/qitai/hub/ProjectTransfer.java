package cn.qitai.hub;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;
import android.webkit.*;
import java.util.*;
import java.util.function.BooleanSupplier;
import java.util.function.Consumer;
import org.json.JSONObject;

/**
 * Handoff between two WebView origins. Only inert, network-disabled documents
 * ever see both copies. The loaded project is not given a JS bridge, API token,
 * cookie dump, or a general purpose request/transfer capability.
 */
final class ProjectTransfer {
    private static final String BLANK =
        "<!doctype html><meta charset=utf-8><meta http-equiv=Content-Security-Policy "
        + "content=\"default-src 'none';form-action 'none';base-uri 'none'\">";
    private static final String READ =
        "function read(){return Object.keys(localStorage).sort().map(k=>[k,localStorage.getItem(k)]);}";
    private static final String EXPORT = "(()=>{" + READ + "return window.__before=read();})()";
    private final Handler timer = new Handler(Looper.getMainLooper());
    private final Context context;
    private final SharedPreferences prefs;
    private final BooleanSupplier current;
    private final Consumer<Boolean> done;
    private final ProjectState project;
    private final String source;
    private WebView blank;
    private boolean closed;
    private final Runnable expire = () -> finish(false);

    ProjectTransfer(Context context, SharedPreferences prefs, ProjectState project, String source,
                    BooleanSupplier current, Consumer<Boolean> done) {
        this.context = context;
        this.prefs = prefs;
        this.project = project;
        this.source = project.previous(source);
        this.current = current;
        this.done = done;
    }

    void start() {
        if (source.isEmpty()) { finish(true); return; }
        timer.postDelayed(expire,9000);
        inspect(source, old -> {
            if (!valid(old)) { finish(false); return; }
            inspect(project.origin, destination -> {
                if (!valid(destination)) { finish(false); return; }
                // Do not replace an independently edited destination, including
                // data created on that address before upgrading the app.
                if (!ProjectState.replaceable(old,destination,"[]",prefs.getString(stamp(project.origin),""))) {
                    finish(false);
                    return;
                }
                if (old.equals(destination)) { moved(old); return; }
                String data = JSONObject.quote(old).replace("\u2028","\\u2028").replace("\u2029","\\u2029");
                String write = "(()=>{" + READ +
                    "const previous=read(),next=JSON.parse(" + data + ");" +
                    "if(JSON.stringify(previous)!==JSON.stringify(window.__before))return false;" +
                    "function replace(entries){localStorage.clear();entries.forEach(([k,v])=>localStorage.setItem(k,v));}" +
                    "try{replace(next);return true;}catch(e){replace(previous);return false;}})()";
                if (current.getAsBoolean() && !closed) {
                    blank.evaluateJavascript(write, ok -> {
                        if ("true".equals(ok)) moved(old); else finish(false);
                    });
                } else finish(false);
            });
        });
    }

    private String stamp(String origin) { return project.key + ".departed." + origin; }

    private boolean valid(String value) {
        return !closed && current.getAsBoolean() && value != null && value.length() <= 6 * 1024 * 1024
            && value.startsWith("[") && value.endsWith("]");
    }

    private void moved(String data) {
        if (closed || !current.getAsBoolean()) { finish(false); return; }
        prefs.edit().putString(stamp(source),ProjectState.hash(data)).apply();
        finish(true);
    }

    private void inspect(String origin, Consumer<String> result) {
        if (closed || !current.getAsBoolean()) { finish(false); return; }
        dispose();
        WebView view = new WebView(context);
        blank = view;
        WebSettings settings = view.getSettings();
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setBlockNetworkLoads(true);
        settings.setDomStorageEnabled(true);
        settings.setJavaScriptEnabled(true);
        view.setWebViewClient(new WebViewClient(){
            private boolean loaded;
            @Override public void onPageFinished(WebView v, String url) {
                if (closed || loaded || v != blank) return;
                loaded = true;
                v.evaluateJavascript(EXPORT, raw -> {
                    if (!closed && v == blank) result.accept(raw);
                });
            }
        });
        view.loadDataWithBaseURL(origin + "/",BLANK,"text/html","UTF-8",null);
    }

    private void finish(boolean copied) {
        if (closed) return;
        close();
        if (!current.getAsBoolean()) { done.accept(false); return; }
        if (copied && !source.isEmpty() && "service".equals(project.kind)) {
            CookieManager jar = CookieManager.getInstance();
            Map<String,String> old = project.cookies(jar.getCookie(source + "/"));
            Map<String,String> existing = project.cookies(jar.getCookie(project.origin + "/"));
            String cookies = project.key + ".cookies.";
            if (!ProjectState.replaceable(old.toString(),existing.toString(),"{}",
                    prefs.getString(cookies + project.origin,""))) {
                done.accept(false);
                return;
            }
            prefs.edit().putString(cookies + source,ProjectState.hash(old.toString())).apply();
            // Copy only root cookies for this backend, as nonpersistent HttpOnly
            // session cookies. Never make a server-only session readable by JS.
            for (String name : existing.keySet()) {
                if (!old.containsKey(name)) jar.setCookie(project.origin + "/",
                    name + "=; Max-Age=0; Path=/; HttpOnly; SameSite=Lax");
            }
            for (Map.Entry<String,String> entry : old.entrySet()) {
                jar.setCookie(project.origin + "/",entry.getKey() + "=" + entry.getValue() +
                    "; Path=/; HttpOnly; SameSite=Lax");
            }
        }
        done.accept(copied);
    }

    private void dispose() {
        if (blank != null) {
            WebView old = blank;
            blank = null;
            old.stopLoading();
            old.destroy();
        }
    }

    void close() {
        closed = true;
        timer.removeCallbacks(expire);
        dispose();
    }
}

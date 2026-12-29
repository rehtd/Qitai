package cn.qitai.hub;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.os.Handler;
import java.io.IOException;

/** A network change wakes the selector. Only a successful signed check can switch origins. */
final class RouteMonitor {
    interface Listener {
        void selected(String base);
        void changed();
    }
    private final Handler handler;
    private final SharedPreferences prefs;
    private final Listener listener;
    private final ConnectivityManager manager;
    private boolean registered, running, dirty, closed, active;
    private Network current;
    private int transports = -1;
    private final Runnable tick = this::check;
    private final SharedPreferences.OnSharedPreferenceChangeListener changed = (p,key) -> {
        if ("base".equals(key)) request();
    };
    private final ConnectivityManager.NetworkCallback network = new ConnectivityManager.NetworkCallback() {
        @Override public void onAvailable(Network n) {
            boolean initial = current == null && transports == -1;
            current = n;
            transports = 0;
            if (!initial) networkChanged();
        }
        @Override public void onLost(Network n) {
            if (n.equals(current)) {
                current = null;
                networkChanged();
            }
        }
        @Override public void onCapabilitiesChanged(Network n, NetworkCapabilities c) {
            if (!n.equals(current)) return;
            int mask = 1;
            for (int i = 0; i <= NetworkCapabilities.TRANSPORT_VPN; ++i)
                if (c.hasTransport(i)) mask |= 2 << i;
            if (transports > 0 && mask != transports) networkChanged();
            transports = mask;
        }
    };

    RouteMonitor(Context owner, Handler handler, SharedPreferences prefs, Listener listener) {
        this.handler = handler;
        this.prefs = prefs;
        this.listener = listener;
        manager = owner.getSystemService(ConnectivityManager.class);
        try {
            manager.registerDefaultNetworkCallback(network, handler);
            registered = true;
        } catch (RuntimeException unavailable) { /* The periodic check remains available. */ }
        prefs.registerOnSharedPreferenceChangeListener(changed);
    }

    private void networkChanged() {
        if (closed) return;
        Routes.invalidate(prefs);
        listener.changed();
        request();
    }

    void resume() {
        active = true;
        request();
    }

    void pause() {
        active = false;
        handler.removeCallbacks(tick);
    }

    void request() {
        if (!active || closed) return;
        handler.removeCallbacks(tick);
        handler.post(tick);
    }

    private void check() {
        if (!active || closed || !prefs.contains("token")) return;
        if (running) { dirty = true; return; }
        running = true;
        new Thread(() -> {
            String result;
            try { result = Routes.resolve(prefs).base; }
            catch (IOException disconnected) { result = ""; }
            final String base = result;
            handler.post(() -> {
                running = false;
                if (!active || closed) return;
                handler.removeCallbacks(tick);
                handler.postDelayed(tick, dirty ? 0 : 12000);
                dirty = false;
                if (!base.isEmpty() && Routes.trusted(prefs, base)) listener.selected(base);
            });
        }, "qitai-route").start();
    }

    void close() {
        closed = true;
        pause();
        prefs.unregisterOnSharedPreferenceChangeListener(changed);
        if (registered) {
            try { manager.unregisterNetworkCallback(network); }
            catch (RuntimeException ignored) {}
        }
    }
}

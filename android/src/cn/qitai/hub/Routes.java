package cn.qitai.hub;

import android.content.SharedPreferences;
import java.io.IOException;
import java.io.InterruptedIOException;
import java.util.LinkedHashSet;
import java.util.Set;
import java.util.concurrent.TimeUnit;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * One paired computer, multiple untrusted private IPv4 address hints.
 * Only resolve() performs I/O. Never hold the UI-facing lock during probes.
 */
final class Routes {
    private Routes() {}

    private static final String LAN = "routeLan", TAIL = "routeTail", MODE = "routeMode";
    private static final Object CHECK = new Object();
    private static final long RECHECK = TimeUnit.SECONDS.toNanos(8);
    private static final long VALID = TimeUnit.SECONDS.toNanos(26);
    private static final long BACKOFF = TimeUnit.SECONDS.toNanos(1);
    private static long generation, verifiedAt, failedAt;
    private static Session trustedSession, unavailable;

    static String mode(SharedPreferences prefs) {
        String mode = prefs.getString(MODE, "auto");
        return "manual".equals(mode) || "tail".equals(mode) ? mode : "auto";
    }

    static synchronized void setMode(SharedPreferences prefs, String mode) {
        if (!"manual".equals(mode) && !"auto".equals(mode) && !"tail".equals(mode))
            throw new IllegalArgumentException("无效的线路模式。");
        invalidate(prefs);
        prefs.edit().putString(MODE, mode).apply();
    }

    /** Call as part of a disconnect or new pairing transaction, not on a route change. */
    static synchronized SharedPreferences.Editor clear(SharedPreferences.Editor editor) {
        reset();
        return editor.remove(LAN).remove(TAIL).remove(MODE);
    }

    private static void reset() {
        generation++;
        trustedSession = unavailable = null;
    }

    static synchronized void invalidate(SharedPreferences prefs) {
        reset();
    }

    private static String normal(String address) {
        try { return ConnectionHints.origin(address); }
        catch (IOException invalid) { return ""; }
    }

    static boolean isTail(String address) {
        return normal(address).startsWith("http://100.");
    }

    static boolean isTail(SharedPreferences prefs, String address) {
        String target = normal(address);
        if (target.isEmpty() || target.equals(prefs.getString(LAN, ""))) return false;
        return target.equals(prefs.getString(TAIL, "")) || isTail(target);
    }

    private static String pin(SharedPreferences prefs) {
        return BuildInfo.UNIVERSAL ? prefs.getString("serverKey", "") : BuildInfo.UPDATE_KEY;
    }

    /**
     * Preserve both roles even on networks where the VPN uses an ordinary
     * private address. The port is part of each canonical origin.
     */
    static synchronized void remember(SharedPreferences prefs, String base, JSONObject state) {
        String current = normal(base);
        if (state == null || current.isEmpty() || !current.equals(prefs.getString("base", ""))
                || !prefs.contains("token")) return;
        String lan = "", tail = "";
        JSONArray rows = state.optJSONArray("routes");
        if (rows != null) {
            for (int i = 0; i < Math.min(8, rows.length()); i++) {
                JSONObject row = rows.optJSONObject(i);
                if (row == null || !(row.opt("tail") instanceof Boolean)) continue;
                String endpoint = normal(row.optString("address"));
                if (endpoint.isEmpty()) continue;
                if (row.optBoolean("tail")) {
                    if (tail.isEmpty() || endpoint.equals(current)) tail = endpoint;
                } else if (lan.isEmpty() || endpoint.equals(current)) lan = endpoint;
            }
        }
        JSONObject alt = state.optJSONObject("alternate");
        if ((lan.isEmpty() || tail.isEmpty() || lan.equals(tail)) && alt != null
                && alt.opt("tail") instanceof Boolean) {
            String other = ConnectionHints.alternate(current, alt.optString("address"));
            if (!other.isEmpty()) {
                lan = alt.optBoolean("tail") ? current : other;
                tail = alt.optBoolean("tail") ? other : current;
            }
        }
        if (lan.equals(tail) || (!current.equals(lan) && !current.equals(tail))) return;
        SharedPreferences.Editor edit = prefs.edit();
        if (!lan.isEmpty()) edit.putString(LAN, lan);
        else if (current.equals(prefs.getString(LAN, ""))) edit.remove(LAN);
        if (!tail.isEmpty()) edit.putString(TAIL, tail);
        else if (current.equals(prefs.getString(TAIL, ""))) edit.remove(TAIL);
        edit.apply();
    }

    /** Immutable snapshot checked before disclosing a token and again before commit. */
    private static final class Session {
        final long revision = generation;
        final String base, token, key, mode;

        Session(SharedPreferences prefs) {
            base = prefs.getString("base", "");
            token = prefs.getString("token", "");
            key = pin(prefs);
            mode = Routes.mode(prefs);
        }

        boolean matches(SharedPreferences prefs) {
            return revision == generation && base.equals(prefs.getString("base", ""))
                    && token.equals(prefs.getString("token", "")) && key.equals(pin(prefs))
                    && mode.equals(Routes.mode(prefs));
        }

        void check(SharedPreferences prefs) throws InterruptedIOException {
            synchronized (Routes.class) {
                if (!matches(prefs)) throw new InterruptedIOException("网络或配对已变化，请重试。");
            }
        }
    }

    /** Suitable for a WebView request gate. A remembered address alone is never trusted. */
    static synchronized boolean trusted(SharedPreferences prefs, String base) {
        return trustedSession != null && trustedSession.matches(prefs)
                && trustedSession.base.equals(normal(base)) && System.nanoTime() - verifiedAt < VALID;
    }

    private static Set<String> candidates(SharedPreferences prefs, Session session) {
        Set<String> all = new LinkedHashSet<>();
        all.add(normal(session.base));
        if ("manual".equals(session.mode)) return all;
        all.add(normal(prefs.getString(LAN, "")));
        all.add(normal(prefs.getString(TAIL, "")));
        all.add(normal(prefs.getString("previousBase", "")));
        all.remove("");
        Set<String> ordered = new LinkedHashSet<>();
        boolean preferTail = "tail".equals(session.mode);
        for (String choice : all) if (isTail(prefs, choice) == preferTail) ordered.add(choice);
        ordered.addAll(all);
        return ordered;
    }

    /** Always called on a worker. Concurrent UI, update and inbox callers share one check. */
    static HubApi resolve(SharedPreferences prefs) throws IOException {
        return resolve(prefs, false);
    }

    /** Jobs can wake on a different network with no foreground network callback. */
    static HubApi resolve(SharedPreferences prefs, boolean fresh) throws IOException {
        long started = System.nanoTime();
        synchronized (CHECK) {
            Session session;
            synchronized (Routes.class) {
                if (trustedSession != null && trustedSession.matches(prefs)
                        && (!fresh || verifiedAt - started >= 0)
                        && System.nanoTime() - verifiedAt < RECHECK)
                    return new HubApi(trustedSession.base, trustedSession.token);
                if (unavailable != null && unavailable.matches(prefs)
                        && System.nanoTime() - failedAt < BACKOFF)
                    throw new IOException("当前没有可用线路。");
                session = new Session(prefs);
                if (session.token.isEmpty() || session.key.isEmpty() || normal(session.base).isEmpty())
                    throw new HubApi.Unpaired();
            }
            for (String target : candidates(prefs, session)) {
                session.check(prefs);
                try {
                    // Probe an untrusted address without a credential. The signed
                    // challenge must attest this exact origin and the pinned key.
                    PairingIdentity identity = new HubApi(target, "").probe(session.key);
                    session.check(prefs);
                    HubApi api = new HubApi(target, session.token);
                    api.validatePair(identity);
                    session.check(prefs);
                    JSONObject hints = null;
                    try { hints = api.routes(); }
                    catch (HubApi.Unpaired revoked) { throw revoked; }
                    catch (Exception unsupported) { /* Retain the last known hints. */ }

                    synchronized (Routes.class) {
                        session.check(prefs);
                        if (!target.equals(session.base)) {
                            prefs.edit().putString("base", target).putString("previousBase", session.base).apply();
                        }
                        remember(prefs, target, hints);
                        trustedSession = new Session(prefs);
                        verifiedAt = System.nanoTime();
                        unavailable = null;
                    }
                    return api;
                } catch (HubApi.Unpaired revoked) {
                    // A verified host rejected this credential. Do not try it elsewhere.
                    synchronized (Routes.class) {
                        session.check(prefs);
                        trustedSession = null;
                    }
                    throw revoked;
                } catch (Exception offline) {
                    session.check(prefs);
                }
            }
            synchronized (Routes.class) {
                session.check(prefs);
                trustedSession = null;
                unavailable = session;
                failedAt = System.nanoTime();
            }
            throw new IOException("暂时无法连接已配对的电脑。");
        }
    }
}

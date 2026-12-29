package cn.qitai.hub;

import android.content.SharedPreferences;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.*;
import org.json.*;

/** Route selection with real signed computer identities and an in-memory transport. */
public final class RoutesTest {
    static final String LAN = "http://192.168.1.2:8787";
    static final String REMOTE = "http://100.83.17.4:8790";
    static final String VPN = "http://192.168.1.2:8788";
    static final String NONCE = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    static final String DEVICE = "paired-device";
    private static Path work;

    static String read(String fixture) throws Exception {
        return new String(Files.readAllBytes(work.resolve(fixture + ".json")), StandardCharsets.UTF_8);
    }

    private static final class Preferences implements SharedPreferences {
        final Map<String, String> values = new ConcurrentHashMap<>();
        public boolean contains(String key) { return values.containsKey(key); }
        public String getString(String key, String fallback) { return values.getOrDefault(key, fallback); }
        public Editor edit() {
            return new Editor() {
                final Map<String, String> updates = new HashMap<>();
                public Editor putString(String key, String value) { updates.put(key, value); return this; }
                public Editor remove(String key) { return putString(key, null); }
                public void apply() {
                    updates.forEach((k, v) -> {
                        if (v == null) values.remove(k);
                        else values.put(k, v);
                    });
                }
            };
        }
    }

    private static JSONObject hints(String remote) throws Exception {
        return new JSONObject().put("routes", new JSONArray()
                .put(new JSONObject().put("address", "127.0.0.1:8787").put("tail", true))
                .put(new JSONObject().put("address", "192.168.1.2:8787").put("tail", false))
                .put(new JSONObject().put("address", remote).put("tail", true)));
    }

    private static void reject(SharedPreferences prefs, Class<? extends IOException> type) throws Exception {
        try { Routes.resolve(prefs, true); }
        catch (IOException expected) {
            if (type.isInstance(expected)) return;
            throw expected;
        }
        throw new AssertionError("Unexpected success");
    }

    public static void main(String[] args) throws Exception {
        work = Paths.get(args[0]);
        String pin = PairingIdentity.verify(read("primary-proof"), NONCE, "").encoded;
        Preferences prefs = new Preferences();
        prefs.edit().putString("serverKey", pin).putString("base", LAN)
                .putString("token", DEVICE).putString("offlineHost.project", "192.168.1.2").apply();
        HubApi.proofs.put(LAN, "primary-probe");
        HubApi.proofs.put(REMOTE, "remote-probe");
        HubApi.proofs.put(VPN, "same-ip-probe");
        HubApi.hints = hints(REMOTE);
        assert "auto".equals(Routes.mode(prefs));
        assert !Routes.trusted(prefs, LAN);

        ExecutorService pool = Executors.newFixedThreadPool(8);
        try {
            List<Future<HubApi>> results = new ArrayList<>();
            for (int i = 0; i < 8; i++) results.add(pool.submit(() -> Routes.resolve(prefs)));
            for (Future<HubApi> result : results) assert LAN.equals(result.get().base);
        } finally { pool.shutdownNow(); }
        assert HubApi.probes.equals(Collections.singletonList(LAN));
        assert HubApi.authenticated.equals(Collections.singletonList(LAN));
        assert Routes.trusted(prefs, LAN) && !Routes.trusted(prefs, REMOTE);

        // An Android job waking without a WebView must bypass positive route cache.
        HubApi.proofs.remove(LAN);
        assert REMOTE.equals(Routes.resolve(prefs, true).base);
        assert REMOTE.equals(prefs.values.get("base")) && LAN.equals(prefs.values.get("previousBase"));
        assert Routes.trusted(prefs, REMOTE) && !Routes.trusted(prefs, LAN);
        HubApi.proofs.put(LAN, "primary-probe");
        assert LAN.equals(Routes.resolve(prefs, true).base);
        assert "192.168.1.2".equals(prefs.values.get("offlineHost.project"));

        Routes.setMode(prefs, "tail");
        assert !Routes.trusted(prefs, LAN);
        assert REMOTE.equals(Routes.resolve(prefs).base);
        Routes.setMode(prefs, "manual");
        HubApi.proofs.remove(REMOTE);
        HubApi.probes.clear();
        reject(prefs, IOException.class);
        assert HubApi.probes.equals(Collections.singletonList(REMOTE));
        assert !Routes.trusted(prefs, REMOTE) && REMOTE.equals(prefs.values.get("base"));
        Routes.setMode(prefs, "tail");
        assert LAN.equals(Routes.resolve(prefs).base);

        // A foreign key, replay for another origin, or invalid hint never gets a device token.
        HubApi.proofs.put(LAN, "second-probe");
        HubApi.proofs.put(REMOTE, "primary-probe");
        HubApi.authenticated.clear();
        Routes.setMode(prefs, "auto");
        reject(prefs, IOException.class);
        assert HubApi.authenticated.isEmpty();
        assert LAN.equals(prefs.values.get("base")) && !Routes.trusted(prefs, LAN);
        int probes = HubApi.probes.size();
        reject(prefs, IOException.class);
        assert probes == HubApi.probes.size();
        Routes.invalidate(prefs);
        HubApi.proofs.put(REMOTE, "remote-probe");
        assert REMOTE.equals(Routes.resolve(prefs).base);
        assert HubApi.authenticated.equals(Collections.singletonList(REMOTE));

        // Revoked authorization on the signed host must not cause a fallback to another IP.
        HubApi.probes.clear();
        HubApi.proofs.put(LAN, "primary-probe");
        HubApi.revoked = true;
        reject(prefs, HubApi.Unpaired.class);
        assert HubApi.probes.equals(Collections.singletonList(LAN));
        assert REMOTE.equals(prefs.values.get("base")) && !Routes.trusted(prefs, REMOTE);
        HubApi.revoked = false;

        // Neither an invalidated probe nor the previous pairing can win a late race.
        HubApi.authenticated.clear();
        HubApi.afterProbe = () -> Routes.invalidate(prefs);
        reject(prefs, InterruptedIOException.class);
        assert HubApi.authenticated.isEmpty();
        HubApi.afterProbe = null;
        HubApi.afterAuth = () -> prefs.edit().putString("token", "other").apply();
        reject(prefs, InterruptedIOException.class);
        assert REMOTE.equals(prefs.values.get("base")) && !Routes.trusted(prefs, LAN);
        HubApi.afterAuth = null;
        prefs.edit().putString("token", DEVICE).apply();
        assert LAN.equals(Routes.resolve(prefs).base);

        // A private mesh can expose the same IP with another port. Explicit roles win.
        HubApi.hints = hints(VPN);
        Routes.remember(prefs, LAN, HubApi.hints);
        assert Routes.isTail(prefs, VPN) && !Routes.isTail(prefs, LAN);
        Routes.setMode(prefs, "tail");
        assert VPN.equals(Routes.resolve(prefs).base);
        Routes.setMode(prefs, "auto");
        assert LAN.equals(Routes.resolve(prefs).base);

        // Old paired desktops supply only state.alternate. Forget unrelated route cache on unpair.
        Routes.clear(prefs.edit()).remove("previousBase").apply();
        assert !Routes.isTail(prefs, VPN) && !Routes.trusted(prefs, LAN);
        HubApi.hints = new JSONObject().put("alternate", new JSONObject()
                .put("address", "100.83.17.4:8790").put("tail", true));
        Routes.remember(prefs, LAN, HubApi.hints);
        assert Routes.isTail(prefs, REMOTE);
        Routes.clear(prefs.edit()).apply();
        HubApi.hints.put("routes", new JSONArray().put(new JSONObject().put("address", LAN).put("tail", false)));
        Routes.remember(prefs, LAN, HubApi.hints);
        HubApi.proofs.remove(LAN);
        assert REMOTE.equals(Routes.resolve(prefs).base);
        assert DEVICE.equals(prefs.values.get("token")) && pin.equals(prefs.values.get("serverKey"));
        prefs.edit().remove("serverKey").apply();
        reject(prefs, HubApi.Unpaired.class);
        System.out.println("Routes: verified failover, preference, recovery, background recheck and session races OK");
    }
}

/** Deterministic test double. The same PairingIdentity implementation verifies every proof. */
final class HubApi {
    static final class Unpaired extends IOException {}
    static final Map<String, String> proofs = new HashMap<>();
    static final List<String> probes = new ArrayList<>(), authenticated = new ArrayList<>();
    static JSONObject hints;
    static boolean revoked;
    static Runnable afterProbe, afterAuth;
    final String base, token;

    HubApi(String address, String device) throws IOException {
        base = ConnectionHints.origin(address);
        token = device;
    }

    PairingIdentity probe(String key) throws Exception {
        assert token.isEmpty();
        probes.add(base);
        String proof = proofs.get(base);
        if (proof == null) throw new IOException("Offline");
        PairingIdentity identity = PairingIdentity.probe(RoutesTest.read(proof), RoutesTest.NONCE, key, base);
        if (afterProbe != null) afterProbe.run();
        return identity;
    }

    void validatePair(PairingIdentity identity) throws Exception {
        assert RoutesTest.DEVICE.equals(token);
        authenticated.add(base);
        if (revoked) throw new Unpaired();
        identity.verifyRelease(RoutesTest.read("primary-release"));
        if (afterAuth != null) afterAuth.run();
    }

    JSONObject routes() throws Exception { return hints; }
}

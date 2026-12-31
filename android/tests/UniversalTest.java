package cn.qitai.hub;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import org.json.JSONObject;

/** Cross-check a clean universal build against two disposable, independent Python instances. */
public final class UniversalTest {
    private static Path work;
    private static String read(String name) throws Exception {
        return new String(Files.readAllBytes(work.resolve(name + ".json")), StandardCharsets.UTF_8);
    }
    private interface Action { void run() throws Exception; }
    private static void reject(Action action) throws Exception {
        try { action.run(); }
        catch (Exception expected) { return; }
        throw new AssertionError("unexpected acceptance");
    }

    public static void main(String[] args) throws Exception {
        work = Paths.get(args[0]);
        File phone = work.resolve("public-phone").toFile();
        String nonce = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
        String projectNonce = "11111111111111111111111111111111";
        String id = "0123456789abcdef";
        PairingIdentity first = PairingIdentity.verify(read("primary-proof"), nonce, "");
        PairingIdentity second = PairingIdentity.verify(read("second-proof"), nonce, "");
        assert !first.encoded.equals(second.encoded);
        assert read("primary-display").equals(JSONObject.quote(first.fingerprint));
        assert read("second-display").equals(JSONObject.quote(second.fingerprint));
        assert first.encoded.equals(PairingIdentity.verify(read("primary-proof"), nonce, first.encoded).encoded);
        reject(() -> PairingIdentity.verify(read("second-proof"), nonce, first.encoded));
        reject(() -> PairingIdentity.verify(read("primary-proof"), projectNonce, ""));
        reject(() -> PairingIdentity.verify(read("primary-proof"), "", ""));
        reject(() -> PairingIdentity.verify(read("primary-release"), nonce, ""));
        JSONObject changed = new JSONObject(read("primary-proof")).put("publicKey", second.encoded);
        reject(() -> PairingIdentity.verify(changed.toString(), nonce, ""));
        String address = "http://192.168.1.2:8787";
        String remote = "http://100.83.17.4:8790";
        assert remote.equals(ConnectionHints.origin("100.83.17.4:8790"));
        assert address.equals(ConnectionHints.origin("192.168.1.2"));
        assert remote.equals(ConnectionHints.alternate(address, remote));
        assert address.equals(ConnectionHints.alternate(remote, address));
        assert ConnectionHints.alternate(address, "192.168.1.2:8787").isEmpty();
        assert ConnectionHints.alternate("", remote).isEmpty();
        for (String invalid : new String[]{"", "100.63.0.1", "100.128.0.1", "127.0.0.1",
                "https://192.168.1.1", "172.32.1.1", "10.0.0.1:1023", "192.168.1.1:65536",
                "192.168.1.1@8.8.8.8", "10.2.3.4:8787/path", "10.2.3.4#hash", "192.168.1.1?token=1"}) {
            reject(() -> ConnectionHints.origin(invalid));
            assert ConnectionHints.alternate(address, invalid).isEmpty();
        }
        String probe = read("primary-probe");
        assert first.encoded.equals(PairingIdentity.probe(probe, nonce, first.encoded, address).encoded);
        String remoteProof = read("remote-probe");
        assert first.encoded.equals(PairingIdentity.probe(remoteProof, nonce, first.encoded, remote).encoded);
        reject(() -> PairingIdentity.probe(probe, nonce, first.encoded, remote));
        reject(() -> PairingIdentity.probe(remoteProof, nonce, first.encoded, address));
        reject(() -> PairingIdentity.probe(remoteProof, nonce, second.encoded, remote));
        reject(() -> PairingIdentity.probe(probe, projectNonce, first.encoded, address));
        reject(() -> PairingIdentity.probe(probe, nonce, second.encoded, address));
        reject(() -> PairingIdentity.probe(probe, nonce, "", address));
        reject(() -> PairingIdentity.probe(probe, nonce, first.encoded, "http://192.168.1.3:8787"));
        reject(() -> PairingIdentity.probe(probe, nonce, first.encoded, "http://192.168.1.2:8790"));
        reject(() -> PairingIdentity.probe(read("primary-proof"), nonce, first.encoded, address));
        reject(() -> PairingIdentity.verify(probe, nonce, first.encoded));
        assert ConnectionHints.newer("1.10.0", "1.9.0");
        assert !ConnectionHints.newer("1.8.0", "1.8.0");
        assert !ConnectionHints.newer("1.10.0-beta", "1.9.0");
        assert !ConnectionHints.newer("10000000000000.2.0", "1.9.0");
        String apk = "/android/Qitai-Universal.apk";
        assert ConnectionHints.download(address, "local", address + apk, "1.9.1");
        assert !ConnectionHints.download(address, "local", "http://192.168.1.5:8787" + apk, "1.9.1");
        assert !ConnectionHints.download(address, "local", address + apk + "?spoof", "1.9.1");
        assert ConnectionHints.download(address, "github", "https://github.com/me/project/releases/download/v1.9.1/Qitai-Universal.apk", "1.9.1");
        assert !ConnectionHints.download(address, "github", "https://github.com/me/project/releases/download/v1.9.1/Qitai-Universal.apk", "1.9.2");
        assert !ConnectionHints.download(address, "github", "https://github.com@outside.invalid/me/project/releases/latest", "1.9.1");
        java.net.InetAddress local = java.net.InetAddress.getByName("192.168.1.4");
        java.net.InetAddress peer = java.net.InetAddress.getByName("192.168.1.2");
        String hint = "QITAI_HUB_1 " + nonce + " ";
        assert "8787".equals(ConnectionHints.reply(hint + "8787", nonce, local, 24, peer));
        for (String bad : new String[]{"80", "8787\n", "65536", "0x0", "", "01024"})
            assert ConnectionHints.reply(hint + bad, nonce, local, 24, peer) == null;
        for (String invalid : new String[]{"192.168.1.0", "192.168.1.255", "192.168.1.4", "192.168.2.5", "100.64.1.1", "8.8.8.8", "::1"})
            assert ConnectionHints.reply(hint + "8787", nonce, local, 24, java.net.InetAddress.getByName(invalid)) == null;
        assert ConnectionHints.reply(hint + "8787", projectNonce, local, 24, peer) == null;
        System.out.println("PASS address-bound probe, discovery hints, version and download policy");
        first.verifyRelease(read("primary-release"));
        second.verifyRelease(read("second-release"));
        reject(() -> first.verifyRelease(read("primary-proof")));
        reject(() -> first.verifyRelease(read("second-release")));

        // Trusting a server to sign project data never permits it to stage executable manager UI.
        BundleStore app = new BundleStore(phone);
        app.installBuiltin(Files.newInputStream(work.resolve("ui.zip")));
        reject(() -> BundleStore.verify(read("primary-release")));
        assert app.active() == 1 && app.pending() == 0 && app.read(1, "app.js").length > 0;

        // A fresh APK cannot assume the first signed publisher UI is newer.
        BundleStore publisher = new BundleStore(phone, first.encoded, true);
        publisher.installBuiltin(Files.newInputStream(work.resolve("ui.zip")));
        BundleStore.Release old = publisher.authenticate(read("primary-release"));
        assert publisher.wire(old.version) == 1;
        assert !publisher.newerPublisher(old, 1);
        assert publisher.newerPublisher(old, 0);
        assert publisher.active() == 1 && publisher.pending() == 0;
        // The same release remains acceptable on the trusted PC channel.
        publisher.stage(old, Files.readAllBytes(work.resolve("ui.zip")));
        assert publisher.wire(publisher.highest()) == 1;
        assert !publisher.newerPublisher(old, 0);

        reject(() -> new OfflineStore(phone));
        OfflineStore store = new OfflineStore(phone, first.encoded);
        store.sync(id, projectNonce, read("1"),
                (path, hash) -> Files.newInputStream(work.resolve(hash)), null);
        assert store.list().length() == 1;
        reject(() -> store.inspect(id, projectNonce, read("foreign")));
        assert new OfflineStore(phone, second.encoded).list().length() == 0;
        OfflineStore restored = new OfflineStore(phone, first.encoded);
        try (OfflineStore.Snapshot offline = restored.open(id)) {
            assert offline.port == 19102;
            assert offline.request("/", null).status == 200;
        }
        System.out.println("PASS universal pairing, fingerprint, binding, fixed UI, signed offline cold start");
    }
}

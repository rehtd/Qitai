package cn.qitai.hub;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.nio.file.attribute.FileTime;
import java.util.*;
import org.json.JSONObject;

/** Uses a real Python signer, manifest and file stream. No Android SDK or phone required. */
public final class OfflineStoreTest {
    private static final String ID = "0123456789abcdef", OTHER = "aaaabbbbccccdddd";
    private static Path work, phone, folder;
    private static final Map<String, String> fetched = new HashMap<>();

    private static String read(String name) throws IOException {
        return new String(Files.readAllBytes(work.resolve(name + ".json")), StandardCharsets.UTF_8);
    }
    private static String nonce(int n) { return String.join("", Collections.nCopies(32, String.valueOf(n))); }
    private static InputStream fetch(String path, String hash) throws IOException {
        assert !fetched.containsKey(path) : path;
        fetched.put(path, hash);
        return Files.newInputStream(work.resolve(hash));
    }
    private static InputStream unexpected(String path, String hash) {
        throw new AssertionError("unexpected download of " + path);
    }
    private interface Action { void run() throws Exception; }
    private static void reject(Action action) throws Exception {
        try { action.run(); }
        catch (Exception expected) { return; }
        throw new AssertionError("invalid input accepted");
    }
    private static String body(OfflineStore.Response response) throws IOException {
        try (InputStream input = response.body; ByteArrayOutputStream out = new ByteArrayOutputStream()) {
            byte[] buf = new byte[4];
            int n;
            while ((n = input.read(buf)) != -1) out.write(buf, 0, n);
            assert input.read() == -1;
            assert out.size() == Integer.parseInt(response.headers.get("Content-Length"));
            return out.toString("UTF-8");
        }
    }
    private static String get(OfflineStore.Snapshot snap, String path) throws IOException {
        OfflineStore.Response response = snap.request(path, null);
        assert response.status == 200 : path;
        return body(response);
    }
    private static void ranges(OfflineStore.Snapshot snap) throws Exception {
        OfflineStore.Response range = snap.request("/song.mp3", "bytes=3-6");
        assert range.status == 206 && "audio/mpeg".equals(range.mime);
        assert "bytes 3-6/10".equals(range.headers.get("Content-Range"));
        assert range.body.available() == 4 && body(range).equals("3456");
        assert body(snap.request("/song.mp3", "bytes=8-")).equals("89");
        assert body(snap.request("/song.mp3", "bytes=-3")).equals("789");
        assert body(snap.request("/song.mp3", "bytes=8-2147483649")).equals("89");
        try (InputStream in = snap.request("/song.mp3", "bytes=1-3").body) {
            assert in.read() == '1' && in.skip(200) == 2 && in.read() == -1;
        }
        for (String bad : Arrays.asList("bytes=10-", "bytes=-0", "bytes=7-1", "bytes=0-1,3-4", "no")) {
            OfflineStore.Response invalid = snap.request("/song.mp3", bad);
            assert invalid.status == 416 && body(invalid).isEmpty();
            assert "bytes */10".equals(invalid.headers.get("Content-Range"));
        }
        assert snap.request("/empty.txt", "bytes=0-").status == 416;
    }

    public static void main(String[] args) throws Exception {
        work = Paths.get(args[0]);
        phone = Files.createDirectory(work.resolve("phone"));
        folder = phone.resolve("qitai-offline").resolve(ID);
        OfflineStore initial = new OfflineStore(phone.toFile());
        assert initial.list().length() == 0;
        reject(() -> initial.open(ID));
        reject(() -> initial.remove("../../"));
        reject(() -> initial.inspect(ID, null, read("1")));
        reject(() -> initial.inspect(ID, nonce(2), read("1")));
        reject(() -> initial.inspect(OTHER, nonce(1), read("1")));
        for (String bad : Arrays.asList("foreign", "bad-entry", "duplicate", "huge-list", "over", "bad-port",
                "bad-0", "bad-1", "bad-2", "bad-3", "bad-4", "bad-5", "bad-6")) {
            reject(() -> initial.sync(ID, nonce(1), read(bad), OfflineStoreTest::unexpected, null));
        }
        JSONObject large = initial.inspect(ID, nonce(1), read("limit"));
        assert large.getLong("missing") == (4L << 30) && large.getLong("size") == (4L << 30);
        JSONObject info = initial.inspect(ID, nonce(1), read("1"));
        assert info.getLong("size") == 35 && info.getLong("missing") == 29;
        reject(() -> initial.sync(ID, nonce(1), read("1"), (path, sha) -> new ByteArrayInputStream(new byte[100]), null));
        assert initial.list().length() == 0;
        reject(() -> initial.sync(ID, nonce(1), read("1"), (path, hash) -> {
            if ("index.html".equals(path)) initial.discardPartial(ID);
            return fetch(path, hash);
        }, null));
        assert initial.list().length() == 0 && !Files.exists(folder);
        fetched.clear();
        initial.sync(ID, nonce(1), read("1"), OfflineStoreTest::fetch, null);
        assert fetched.size() == 5;
        String oldEntry = fetched.get("index.html"), media = fetched.get("song.mp3");
        assert initial.list().getJSONObject(0).getLong("size") == 35;
        assert initial.inspect(ID, nonce(1), read("1")).getLong("missing") == 0;
        assert initial.inspect(ID, nonce(2), read("2")).getLong("missing") == 13;
        try (OfflineStore.Snapshot page = initial.open(ID)) {
            assert page.name.equals("离线测试") && page.port == 19102 && page.entry.equals("index.html");
            assert OTHER.equals(page.link("/related.html")) && page.link("/unknown") == null;
            assert get(page, "/").equals("old") && get(page, "/文档/").equals("nested");
            assert get(page, "/route/1").equals("old") && get(page, "/empty.txt").isEmpty();
            for (String bad : Arrays.asList("/qitai.json", "/../", "//index.html", "/.hidden", "/absent.js")) {
                assert page.request(bad, null).status == 404 : bad;
            }
            ranges(page);
        }

        // Updating HTML succeeds, then a corrupted JS file interrupts the transfer.
        fetched.clear();
        reject(() -> initial.sync(ID, nonce(2), read("2"), (path, hash) -> {
            if ("main.js".equals(path)) return new ByteArrayInputStream("bad-script".getBytes(StandardCharsets.UTF_8));
            return fetch(path, hash);
        }, null));
        assert fetched.size() == 1 && fetched.containsKey("index.html");
        Files.write(folder.resolve("write-test.part"), new byte[] {42});
        OfflineStore restored = new OfflineStore(phone.toFile());
        assert !Files.exists(folder.resolve("write-test.part"));
        assert restored.inspect(ID, nonce(2), read("2")).getLong("missing") == 10;
        fetched.clear();
        List<Long> progress = new ArrayList<>();
        try (OfflineStore.Snapshot old = restored.open(ID)) {
            assert get(old, "/").equals("old");
            restored.sync(ID, nonce(2), read("2"), OfflineStoreTest::fetch, (received, total) -> {
                assert total == 10 && received <= total;
                progress.add(received);
            });
            assert progress.get(0) == 0 && progress.get(progress.size() - 1) == 10;
            assert fetched.size() == 1 && fetched.containsKey("main.js");
            assert get(old, "/").equals("old") && get(old, "/main.js").equals("old-script");
            assert Files.exists(folder.resolve(oldEntry));
            try (OfflineStore.Snapshot now = restored.open(ID)) {
                assert get(now, "/").equals("new") && get(now, "/main.js").equals("new-script");
                assert now.request("/copy.txt", null).status == 404;
                assert get(now, "/renamed.txt").equals("nested");
            }
        }
        assert !Files.exists(folder.resolve(oldEntry));
        byte[] index = Files.readAllBytes(folder.resolve("current"));
        restored.sync(ID, nonce(3), read("3"), OfflineStoreTest::unexpected, null);
        assert Arrays.equals(index, Files.readAllBytes(folder.resolve("current")));
        restored.sync(ID, nonce(4), read("4"), OfflineStoreTest::unexpected, null);
        assert "重命名".equals(restored.list().getJSONObject(0).getString("name"));
        Path damaged = folder.resolve(media);
        Files.write(damaged, new byte[10]);
        Files.setLastModifiedTime(damaged, FileTime.fromMillis(10000));
        try (OfflineStore.Snapshot page = restored.open(ID)) {
            reject(() -> page.request("/song.mp3", null));
            assert page.request("/route/1", null).status == 404;
        }
        fetched.clear();
        restored.sync(ID, nonce(4), read("4"), OfflineStoreTest::fetch, null);
        assert fetched.size() == 1 && fetched.containsKey("song.mp3");
        fetched.clear();
        restored.sync(OTHER, nonce(5), read("5"), OfflineStoreTest::fetch, null);
        assert restored.list().length() == 2;
        try (OfflineStore.Snapshot pinned = restored.open(ID)) {
            restored.remove(ID);
            reject(() -> restored.open(ID));
            assert restored.list().length() == 1;
            ranges(pinned);
        }
        assert !Files.exists(folder);
        try (OfflineStore.Snapshot other = restored.open(OTHER)) {
            assert get(other, "/").equals("nested");
            assert other.request("/main.js", null).status == 404;
        }
        restored.remove(OTHER);
        assert new OfflineStore(phone.toFile()).list().length() == 0;
        fetched.clear();
        restored.sync(ID, nonce(6), read("6"), OfflineStoreTest::fetch, null);
        assert fetched.size() == 3;
        try (OfflineStore.Snapshot map = new OfflineStore(phone.toFile()).open(ID)) {
            assert map.entry.equals("城市.htm") && get(map, "/").equals("map");
            assert get(map, "/user/123").equals("map");
            assert get(map, "/city.geojson").equals("{}") && get(map, "/model.glb").equals("mesh");
            assert map.request("/draft.csv", null).status == 404;
            assert map.request("/cloud.bin", null).status == 404;
        }
        restored.remove(ID);
        // Startup reclaims orphaned first downloads after seven days, never fresh attempts.
        Files.createDirectory(folder);
        Files.write(folder.resolve(media), new byte[10]);
        new OfflineStore(phone.toFile()).discardExpiredPartials();
        assert Files.exists(folder.resolve(media));
        Files.setLastModifiedTime(folder, FileTime.fromMillis(100000));
        new OfflineStore(phone.toFile()).discardExpiredPartials();
        assert !Files.exists(folder);
        System.out.println("PASS signed offline projects, nonce, 4 GiB bounds, incremental transfer, interruption, "
                + "restart, leases, cleanup, media ranges, local repair and custom map assets");
    }
}

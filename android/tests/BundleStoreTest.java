package cn.qitai.hub;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.Arrays;

/** Run via tests/test_bundles.py. All inputs and simulated app storage are temporary. */
public final class BundleStoreTest {
    private static Path tmp;
    private static byte[] file(String name) throws IOException {
        return Files.readAllBytes(tmp.resolve(name));
    }
    private static BundleStore open() throws Exception {
        BundleStore store = new BundleStore(tmp.toFile());
        store.installBuiltin(new ByteArrayInputStream(file("1.zip")));
        return store;
    }
    private static BundleStore.Release release(int version) throws Exception {
        return BundleStore.verify(new String(file(version + ".json"), StandardCharsets.UTF_8));
    }
    private interface Action { void run() throws Exception; }
    private static void reject(Action action) throws Exception {
        try { action.run(); }
        catch (Exception expected) { return; }
        throw new AssertionError("unexpected acceptance");
    }

    private static void unified() throws Exception {
        File root=tmp.resolve("unified").toFile();
        String key=BuildInfo.UPDATE_KEY;
        String v1=new String(file("1.json"),StandardCharsets.UTF_8);
        String v2=new String(file("2.json"),StandardCharsets.UTF_8);
        String foreign=new String(file("foreign.json"),StandardCharsets.UTF_8);
        BundleStore builtin=new BundleStore(root,"",true);
        builtin.installBuiltin(new ByteArrayInputStream(file("1.zip")));
        assert !builtin.enabled();
        reject(()->builtin.authenticate(v1));
        BundleStore paired=new BundleStore(root,key,true);
        paired.installBuiltin(new ByteArrayInputStream(file("1.zip")));
        assert paired.wire(paired.active())==0;
        reject(()->paired.authenticate(foreign));
        // An official V2.7 APK includes publisher UI #2. Skip #1 and #2 only
        // on that channel. The paired desktop's independent #1 still works.
        String v3=new String(file("3.json"),StandardCharsets.UTF_8);
        assert !paired.newerPublisher(paired.authenticate(v1),2);
        assert !paired.newerPublisher(paired.authenticate(v2),2);
        assert paired.newerPublisher(paired.authenticate(v3),2);
        paired.stage(paired.authenticate(v1),file("1.zip"));
        assert paired.wire(paired.highest())==1 && paired.pending()==0;
        reject(()->paired.stage(paired.authenticate(v1),file("1.zip")));
        reject(()->paired.stage(paired.authenticate(v2),file("1.zip")));
        paired.stage(paired.authenticate(v2),file("2.zip"));
        assert paired.wire(paired.pending())==2;
        String otherKey=new String(file("other.pub"),StandardCharsets.UTF_8);
        BundleStore different=new BundleStore(root,otherKey,true);
        different.installBuiltin(new ByteArrayInputStream(file("1.zip")));
        assert different.pending()==0 && different.wire(different.highest())==0;
        reject(()->different.stage(paired.authenticate(v2),file("2.zip")));
        different.stage(different.authenticate(foreign),file("2.zip"));
        assert different.wire(different.pending())==1;
        assert different.wire(different.activate())==1;
        different.confirm();
        BundleStore interrupted=new BundleStore(root,key,true);
        interrupted.installBuiltin(new ByteArrayInputStream(file("1.zip")));
        assert interrupted.wire(interrupted.activate())==2;
        BundleStore restored=new BundleStore(root,key,true);
        restored.installBuiltin(new ByteArrayInputStream(file("1.zip")));
        assert restored.wire(restored.active())==0 && restored.wire(restored.highest())==2;
        assert Arrays.equals(restored.read(restored.active(),"index.html"),builtin.read(builtin.active(),"index.html"));
        System.out.println("PASS independent issuer counters, identity isolation, replay refusal and interrupted activation");
    }
    public static void main(String[] args) throws Exception {
        tmp = Paths.get(args[0]);
        unified();
        BundleStore initial = open();
        assert initial.active() == 1 && initial.highest() == 1 && initial.pending() == 0;
        reject(() -> initial.read(1, "../index.html"));
        reject(() -> initial.read(1, "assets/../index.html"));
        BundleStore.Release update = release(2);
        assert update.version == 2 && update.notes.equals("新版");
        reject(() -> BundleStore.verify(new String(file("foreign.json"), StandardCharsets.UTF_8)));
        byte[] zip = file("2.zip");
        byte[] damaged = zip.clone();
        damaged[19] ^= 1;
        reject(() -> initial.stage(update, damaged));
        reject(() -> initial.stage(update, Arrays.copyOf(zip, zip.length - 1)));
        assert initial.highest() == 1;
        initial.stage(update, zip);
        reject(() -> initial.stage(update, zip));
        reject(() -> initial.read(2, "index.html"));
        assert initial.active() == 1 && initial.pending() == 2;
        BundleStore next = open();
        assert next.activate() == 2;
        assert !Arrays.equals(next.read(1, "index.html"), next.read(2, "index.html"));
        next.confirm();
        next.stage(release(3), file("3.zip"));
        assert next.activate() == 3;
        // Crash before confirm. Previous confirmed downloaded version must survive.
        BundleStore restored = open();
        assert restored.active() == 2 && restored.pending() == 0 && restored.highest() == 3;
        reject(() -> restored.stage(release(3), file("3.zip")));
        for (int n : new int[]{4,5,6,7}) {
            reject(() -> restored.stage(release(n), file(n + ".zip")));
            assert restored.active() == 2 && restored.highest() == n;
        }
        restored.stage(release(8), file("8.zip"));
        Files.write(tmp.resolve("qitai-web/v8.qtp"), new byte[]{0});
        reject(restored::activate);
        assert restored.active() == 2 && restored.pending() == 0;
        restored.stage(release(9), file("9.zip"));
        assert restored.activate() == 9;
        restored.confirm();
        assert open().rollback() == 2;
        Files.write(tmp.resolve("qitai-web/v2.qtp"), new byte[]{0});
        BundleStore fallback = open();
        assert fallback.active() == 1 && fallback.highest() == 9;
        System.out.println("PASS: signed updates, validation, replay guard, restart, crash, rollback, local corruption");
    }
}

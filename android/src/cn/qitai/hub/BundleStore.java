package cn.qitai.hub;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.security.KeyFactory;
import java.security.MessageDigest;
import java.security.Signature;
import java.security.spec.X509EncodedKeySpec;
import java.util.*;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;
import org.json.JSONObject;

/** Private, signed web resources. Nothing in a ZIP becomes a filesystem path. */
public final class BundleStore {
    private static final int BUILTIN = BuildInfo.BUILTIN_VERSION;
    private static final int MAX_EXPANDED = 4 * 1024 * 1024;
    private static final int MAX_ENVELOPE = 64 * 1024;
    private static final Set<String> FILES = new HashSet<>(Arrays.asList(
            "index.html", "style.css", "app.js", "icon.svg", "harbor.svg",
            "music.svg", "apple.png", "vendor/qr.js", "manifest.webmanifest"));

    private final File directory, index;
    private final String trusted;
    // Public APK version codes and per-publisher release counters are independent.
    private final int offset;
    private byte[] builtInDigest;

    public boolean enabled(){return !trusted.isEmpty();}
    public int wire(int slot){return Math.max(0,slot-offset);}
    public boolean unified(){return offset!=0;}
    public Release authenticate(String json) throws Exception {return verify(json,trusted,offset);}
    private static String partition(String key) throws IOException {
        try {
            byte[] digest=MessageDigest.getInstance("SHA-256").digest(key.getBytes(StandardCharsets.UTF_8));
            return Base64.getUrlEncoder().withoutPadding().encodeToString(digest);
        } catch(Exception ex){throw new IOException(ex);}
    }
    private final Map<Integer, Map<String, byte[]>> cache = new HashMap<>();
    private Slots slots;

    /** Construct once per application process, before creating the first WebView. */
    public BundleStore(File filesDir) throws IOException {
        this(filesDir,BuildInfo.UPDATE_KEY,false);
    }

    BundleStore(File filesDir,String pin,boolean separate) throws IOException {
        trusted=pin;
        offset=separate?BUILTIN:0;
        directory = new File(filesDir,separate?"qitai-ui-"+BUILTIN+"-"+partition(pin):"qitai-web");
        Files.createDirectories(directory.toPath());
        if (Files.isSymbolicLink(directory.toPath())) throw new IOException("更新目录无效");
        index = new File(directory, "slots");
        slots = readSlots();
        // An unconfirmed launch was interrupted. Never try the same release in a loop.
        if (slots.trial) rollback();
    }

    public synchronized void installBuiltin(InputStream zip) throws IOException {
        try (InputStream input = zip) {
            if (!cache.containsKey(BUILTIN)){
                try {
                    MessageDigest d=MessageDigest.getInstance("SHA-256");
                    ByteArrayOutputStream raw=new ByteArrayOutputStream();
                    byte[] b=new byte[8192];
                    int n;
                    while((n=input.read(b))!=-1){
                        if(raw.size()+n>MAX_EXPANDED+65536)throw new IOException();
                        raw.write(b,0,n);
                    }
                    byte[] data=raw.toByteArray();
                    builtInDigest=d.digest(data);
                    cache.put(BUILTIN,unpack(new ByteArrayInputStream(data)));
                } catch(java.security.NoSuchAlgorithmException ex){throw new IOException(ex);}
            }
        }
        if (slots.active < BUILTIN) {
            commit(new Slots(BUILTIN, 0, slots.pending > BUILTIN ? slots.pending : 0,
                    Math.max(BUILTIN, slots.highest), false));
        }
        // Reverify downloaded code after process restart, even if it ran successfully.
        if (!usable(slots.active)) rollback();
        if (slots.pending != 0 && !usable(slots.pending)) {
            commit(new Slots(slots.active, slots.previous, 0, slots.highest, slots.trial));
        }
    }

    // A new APK uses a fresh partition. Do not let an older publisher feed
    // overwrite its built-in UI there. The paired PC has its own counter.
    synchronized boolean newerPublisher(Release info, int floor) {
        return wire(info.version) > floor && info.version > highest();
    }

    public synchronized int active() { return slots.active; }
    public synchronized int pending() { return slots.pending; }
    public synchronized int highest() { return Math.max(BUILTIN, slots.highest); }

    public synchronized byte[] read(int version, String path) throws IOException {
        if (!FILES.contains(path) || version <= 0 ||
                (version != BUILTIN && version != slots.active && version != slots.previous)) {
            throw new FileNotFoundException("该版本或资源不可用");
        }
        if (!usable(version)) throw new IOException("本地资源损坏");
        return cache.get(version).get(path).clone();
    }

    public static final class Release {
        public final int version, size;
        public final String notes, sha256;
        private final byte[] envelope;

        private Release(JSONObject data, byte[] envelope, int offset) throws Exception {
            this.envelope = envelope;
            version = Math.addExact(positiveInt(data, "version"),offset);
            if(offset!=0 && positiveInt(data,"uiGeneration")!=1)
                throw new IOException("界面协议不兼容，请更新电脑端或安装新版栖台。");
            size = positiveInt(data, "size");
            sha256 = data.getString("sha256");
            notes = data.getString("notes");
            if (!"qitai".equals(data.getString("app")) || !sha256.matches("[0-9a-f]{64}")
                    || size > MAX_EXPANDED + 65536) {
                throw new IOException("无效的栖台更新说明");
            }
            if (positiveInt(data, "minShell") > BuildInfo.SHELL_VERSION) {
                throw new IOException("请先安装新版栖台 APK");
            }
        }

        private static int positiveInt(JSONObject obj, String name) throws Exception {
            Object value = obj.get(name);
            if (!(value instanceof Integer || value instanceof Long)) throw new IOException("无效的版本信息");
            long n = ((Number) value).longValue();
            if (n < 1 || n > Integer.MAX_VALUE) throw new IOException("无效的版本信息");
            return (int) n;
        }

        private void check(byte[] zip) throws Exception {
            if (zip.length != size) throw new IOException("更新包下载不完整");
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(zip);
            StringBuilder hex = new StringBuilder(64);
            for (byte b : digest) {
                hex.append(Character.forDigit((b >>> 4) & 15, 16));
                hex.append(Character.forDigit(b & 15, 16));
            }
            if (!sha256.contentEquals(hex)) throw new IOException("更新包校验未通过");
        }
    }

    /** Verify the exact published bytes, without parsing or re-serializing the payload first. */
    public static Release verify(String envelopeJson) throws Exception {
        return verify(envelopeJson,BuildInfo.UPDATE_KEY,0);
    }

    private static Release verify(String envelopeJson,String key,int offset) throws Exception {
        if (key.isEmpty()) throw new IOException("未授权此更新来源");
        byte[] envelope = envelopeJson.getBytes(StandardCharsets.UTF_8);
        if (envelope.length > MAX_ENVELOPE) throw new IOException("更新说明过大");
        JSONObject wrapper = new JSONObject(envelopeJson);
        Base64.Decoder b64 = Base64.getDecoder();
        byte[] payload = b64.decode(wrapper.getString("payload"));
        Signature verifier = Signature.getInstance("SHA256withECDSA");
        verifier.initVerify(KeyFactory.getInstance("EC").generatePublic(
                new X509EncodedKeySpec(b64.decode(key))));
        verifier.update(payload);
        if (!verifier.verify(b64.decode(wrapper.getString("signature")))) {
            throw new IOException("更新签名无效，请确认配对电脑");
        }
        return new Release(new JSONObject(new String(payload, StandardCharsets.UTF_8)), envelope,offset);
    }

    public synchronized void stage(Release supplied, byte[] zip) throws Exception {
        Release info=authenticate(new String(supplied.envelope,StandardCharsets.UTF_8));
        if (info.version <= highest()) throw new IOException("该更新版本已处理");
        info.check(zip);
        if(offset!=0 && slots.active==BUILTIN && slots.pending==0 &&
                MessageDigest.isEqual(builtInDigest,MessageDigest.getInstance("SHA-256").digest(zip))){
            commit(new Slots(BUILTIN,0,0,info.version,false));
            return;
        }
        try {
            unpack(new ByteArrayInputStream(zip));
        } catch (IOException broken) {
            // Only blacklist an invalid package after both signature and digest matched.
            commit(new Slots(slots.active, slots.previous, slots.pending, info.version, slots.trial));
            throw broken;
        }
        atomicWrite(bundle(info.version), out -> {
            out.writeInt(info.envelope.length);
            out.write(info.envelope);
            out.write(zip);
        });
        commit(new Slots(slots.active, slots.previous, info.version, info.version, slots.trial));
    }

    /** The caller must confirm only after the new shell has actually rendered. */
    public synchronized int activate() throws IOException {
        if (slots.pending == 0 || slots.trial) return slots.active;
        cache.remove(slots.pending);
        if (!usable(slots.pending)) {
            commit(new Slots(slots.active, slots.previous, 0, slots.highest, false));
            throw new IOException("更新文件损坏，已保留原版本");
        }
        commit(new Slots(slots.pending, slots.active, 0, slots.highest, true));
        return slots.active;
    }

    public synchronized void confirm() throws IOException {
        if (slots.trial) {
            commit(new Slots(slots.active, slots.previous, slots.pending, slots.highest, false));
        }
    }

    public synchronized int rollback() throws IOException {
        int fallback = slots.previous > BUILTIN && usable(slots.previous) ? slots.previous : BUILTIN;
        commit(new Slots(fallback, 0, 0, highest(), false));
        return slots.active;
    }

    private static Map<String, byte[]> unpack(InputStream source) throws IOException {
        Map<String, byte[]> result = new HashMap<>();
        int remaining = MAX_EXPANDED;
        try (ZipInputStream stream = new ZipInputStream(source)) {
            ZipEntry entry;
            byte[] buf = new byte[16384];
            while ((entry = stream.getNextEntry()) != null) {
                String path = entry.getName();
                if (!FILES.contains(path) || result.containsKey(path)) throw new IOException("更新资源名无效");
                ByteArrayOutputStream data = new ByteArrayOutputStream();
                int count;
                while ((count = stream.read(buf)) != -1) {
                    remaining -= count;
                    if (remaining < 0) throw new IOException("更新解压后超出 4 MiB");
                    data.write(buf, 0, count);
                }
                if (data.size() == 0) throw new IOException("更新含空资源");
                result.put(path, data.toByteArray());
            }
        }
        if (!FILES.equals(result.keySet())) throw new IOException("更新缺少必要文件");
        return result;
    }

    private File bundle(int version) { return new File(directory, "v" + version + ".qtp"); }

    private boolean usable(int version) {
        if (cache.containsKey(version)) return true;
        if (version <= BUILTIN) return false;
        File file = bundle(version);
        if (!file.isFile() || Files.isSymbolicLink(file.toPath())) return false;
        try (DataInputStream in = new DataInputStream(new FileInputStream(file))) {
            int length = in.readInt();
            if (length < 1 || length > MAX_ENVELOPE) return false;
            byte[] manifest = new byte[length];
            in.readFully(manifest);
            Release info = authenticate(new String(manifest, StandardCharsets.UTF_8));
            if (info.version != version || file.length() != 4L + length + info.size) return false;
            byte[] zip = new byte[info.size];
            in.readFully(zip);
            info.check(zip);
            cache.put(version, unpack(new ByteArrayInputStream(zip)));
            return true;
        } catch (Exception invalid) {
            return false;
        }
    }

    private static final class Slots {
        final int active, previous, pending, highest;
        final boolean trial;
        Slots(int active, int previous, int pending, int highest, boolean trial) {
            this.active = active;
            this.previous = previous;
            this.pending = pending;
            this.highest = highest;
            this.trial = trial;
        }
        boolean keep(int version) {
            return version == BUILTIN || version == active || version == previous || version == pending;
        }
    }

    private Slots readSlots() throws IOException {
        if (trusted.isEmpty()) return new Slots(BUILTIN, 0, 0, BUILTIN, false);
        if (index.isFile() && !Files.isSymbolicLink(index.toPath())) {
            try (DataInputStream in = new DataInputStream(new FileInputStream(index))) {
                Slots s = new Slots(in.readInt(), in.readInt(), in.readInt(), in.readInt(), in.readBoolean());
                if (s.active >= 1 && s.highest >= s.active && s.previous >= 0 && s.previous < s.active
                        && (s.pending == 0 || (s.pending > s.active && s.pending <= s.highest))
                        && in.read() == -1) return s;
            } catch (EOFException ignored) {
                // A truncated index never authorizes reading arbitrary downloaded files.
            }
        }
        return new Slots(BUILTIN, 0, 0, BUILTIN, false);
    }

    private void commit(Slots next) throws IOException {
        atomicWrite(index, out -> {
            out.writeInt(next.active);
            out.writeInt(next.previous);
            out.writeInt(next.pending);
            out.writeInt(next.highest);
            out.writeBoolean(next.trial);
        });
        slots = next;
        cache.keySet().removeIf(v -> !next.keep(v));
        File[] files = directory.listFiles();
        if (files != null) {
            for (File file : files) {
                String name = file.getName();
                if (name.matches("v[1-9][0-9]{0,9}\\.qtp") && file.isFile()) {
                    long version = Long.parseLong(name.substring(1, name.length() - 4));
                    if (version <= Integer.MAX_VALUE && !next.keep((int) version)) file.delete();
                }
            }
        }
    }

    private interface Writer { void write(DataOutputStream out) throws IOException; }

    private void atomicWrite(File dest, Writer action) throws IOException {
        File temp = File.createTempFile("write-", ".part", directory);
        try {
            try (FileOutputStream file = new FileOutputStream(temp);
                 DataOutputStream out = new DataOutputStream(file)) {
                action.write(out);
                out.flush();
                file.getFD().sync();
            }
            Files.move(temp.toPath(), dest.toPath(),
                    StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING);
        } finally {
            temp.delete();
        }
    }
}

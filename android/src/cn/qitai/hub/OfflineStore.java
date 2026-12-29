package cn.qitai.hub;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.nio.file.attribute.BasicFileAttributes;
import java.security.KeyFactory;
import java.security.MessageDigest;
import java.security.Signature;
import java.security.spec.X509EncodedKeySpec;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.json.JSONArray;
import org.json.JSONObject;

/**
 * One instance per process. A signed manifest is the only authority for exposed paths.
 * Resource names are virtual. Disk names are validated project IDs and content hashes.
 */
public final class OfflineStore {
    private static final int MAX_ENVELOPE = 3 * 1024 * 1024;
    private static final int MAX_PAYLOAD = 2 * 1024 * 1024;
    private static final int MAX_FILE = 256 * 1024 * 1024;
    private static final long MAX_PROJECT = 4L << 30;
    private static final Pattern ID = Pattern.compile("[0-9a-f]{16}");
    private static final Pattern SHA = Pattern.compile("[0-9a-f]{64}");
    private static final Pattern MIME = Pattern.compile("[A-Za-z0-9.+_-]+/[A-Za-z0-9.+_-]+");
    private static final Pattern RANGE = Pattern.compile("bytes=(\\d*)-(\\d*)", Pattern.CASE_INSENSITIVE);

    public interface Downloader { InputStream open(String path, String sha256) throws Exception; }
    public interface Progress { void update(long received, long total); }

    private static void require(boolean condition) throws IOException {
        if (!condition) throw new IOException("离线项目清单无效，请重新连接电脑。");
    }

    private static int number(JSONObject row, String key, int limit) throws Exception {
        Object value = row.get(key);
        require(value instanceof Integer || value instanceof Long);
        long n = ((Number) value).longValue();
        require(n >= 0 && n <= limit);
        return (int) n;
    }

    private static String string(JSONObject row, String key) throws Exception {
        Object value = row.get(key);
        require(value instanceof String);
        return (String) value;
    }

    private static boolean validPath(String path) {
        if (path.length() > 4096 || path.indexOf('\\') >= 0 || path.indexOf(':') >= 0) return false;
        for (int i = 0; i < path.length(); i++) {
            if (path.charAt(i) < 32 || path.charAt(i) == 127) return false;
        }
        for (String part : path.split("/", -1)) {
            if (part.isEmpty() || part.startsWith(".") || part.endsWith(".") || part.endsWith(" ")
                    || part.equalsIgnoreCase("qitai.json")) return false;
        }
        return true;
    }

    private static final class Asset {
        final String path, hash, mime;
        final int size;
        Asset(JSONObject row) throws Exception {
            path = string(row, "path");
            hash = string(row, "sha256");
            mime = string(row, "mime");
            size = number(row, "size", MAX_FILE);
            require(validPath(path) && SHA.matcher(hash).matches() && MIME.matcher(mime).matches());
        }
        boolean same(Asset other) {
            return other != null && size == other.size && hash.equals(other.hash) && mime.equals(other.mime);
        }
    }

    private static final class Manifest {
        final String id, name, entry;
        final int port;
        final boolean spa;
        final byte[] envelope;
        final Map<String, Asset> files = new LinkedHashMap<>();
        final Map<String, Asset> blobs = new LinkedHashMap<>();
        final Map<String, String> links = new HashMap<>();
        long size, updated;

        Manifest(String id, String nonce, String json, String trustedKey) throws Exception {
            require(json != null && json.length() <= MAX_ENVELOPE);
            envelope = json.getBytes(StandardCharsets.UTF_8);
            require(envelope.length <= MAX_ENVELOPE);
            JSONObject wrapper = new JSONObject(json);
            Base64.Decoder decoder = Base64.getDecoder();
            byte[] payload = decoder.decode(string(wrapper, "payload"));
            require(payload.length <= MAX_PAYLOAD);
            Signature verifier = Signature.getInstance("SHA256withECDSA");
            verifier.initVerify(KeyFactory.getInstance("EC").generatePublic(
                    new X509EncodedKeySpec(decoder.decode(trustedKey))));
            verifier.update(payload);
            if (!verifier.verify(decoder.decode(string(wrapper, "signature")))) {
                throw new IOException("离线项目签名无效，请确认配对电脑。");
            }
            JSONObject data = new JSONObject(new String(payload, StandardCharsets.UTF_8));
            this.id = string(data, "id");
            String issued = string(data, "nonce");
            require(number(data, "schema", 1) == 1 && ID.matcher(this.id).matches()
                    && this.id.equals(id) && issued.matches("[0-9a-f]{32}")
                    && (nonce == null || issued.equals(nonce)));
            name = string(data, "name");
            entry = string(data, "entry");
            port = number(data, "port", 65535);
            require(!name.trim().isEmpty() && name.codePointCount(0, name.length()) <= 60
                    && port >= 1024 && data.get("spa") instanceof Boolean);
            spa = data.getBoolean("spa");
            JSONArray rows = data.getJSONArray("files");
            require(rows.length() > 0 && rows.length() <= 6000);
            for (int i = 0; i < rows.length(); i++) {
                Asset a = new Asset(rows.getJSONObject(i));
                size += a.size;
                require(size <= MAX_PROJECT && files.put(a.path, a) == null);
                Asset previous = blobs.put(a.hash, a);
                require(previous == null || previous.size == a.size);
            }
            require(files.containsKey(entry) && entry.indexOf('/') < 0);
            if (data.has("links")) {
                JSONObject targets = data.getJSONObject("links");
                for (Iterator<String> keys = targets.keys(); keys.hasNext();) {
                    String path = keys.next();
                    String target = string(targets, path);
                    require(validPath(path) && ID.matcher(target).matches());
                    links.put(path, target);
                }
            }
        }

        boolean same(Manifest other) {
            if (other == null || !entry.equals(other.entry) || !name.equals(other.name)
                    || port != other.port || spa != other.spa || !links.equals(other.links)
                    || files.size() != other.files.size()) return false;
            for (Asset a : files.values()) if (!a.same(other.files.get(a.path))) return false;
            return true;
        }

        Asset lookup(String path) {
            if ("/".equals(path)) return files.get(entry);
            if (path == null || !path.startsWith("/")) return null;
            boolean folder = path.endsWith("/");
            String key = path.substring(1, path.length() - (folder ? 1 : 0));
            if (!validPath(key)) return null;
            Asset asset = folder ? null : files.get(key);
            if (asset == null) asset = files.get(key + "/index.html");
            if (asset == null && spa && key.lastIndexOf('.') < key.lastIndexOf('/') + 1) {
                return files.get(entry);
            }
            return asset;
        }
    }

    private static void atomic(File target, Writer writer) throws Exception {
        File part = File.createTempFile("write-", ".part", target.getParentFile());
        try {
            try (FileOutputStream file = new FileOutputStream(part);
                 DataOutputStream out = new DataOutputStream(file)) {
                writer.write(out);
                out.flush();
                file.getFD().sync();
            }
            Files.move(part.toPath(), target.toPath(), StandardCopyOption.ATOMIC_MOVE,
                    StandardCopyOption.REPLACE_EXISTING);
        } finally {
            part.delete();
        }
    }
    private interface Writer { void write(DataOutputStream out) throws Exception; }

    private static String hex(byte[] digest) {
        StringBuilder text = new StringBuilder(64);
        for (byte b : digest) {
            text.append(Character.forDigit((b >>> 4) & 15, 16));
            text.append(Character.forDigit(b & 15, 16));
        }
        return text.toString();
    }

    /** Keep a lease for every WebView so all of its requests see the same generation. */
    private static final class Slot {
        final File folder, index;
        final Set<Snapshot> readers = new HashSet<>();
        final Map<String, Long> verified = new ConcurrentHashMap<>();
        volatile Manifest installed;
        Manifest pending;
        volatile boolean cancelled;
        long lastAttempt;

        Slot(File folder) {
            this.folder = folder;
            index = new File(folder, "current");
            lastAttempt = folder.lastModified(); // Read before cleaning files from interrupted writes.
        }

        File blob(Asset asset) { return new File(folder, asset.hash); }

        void restore(String trustedKey) {
            if (!Files.isRegularFile(index.toPath(), LinkOption.NOFOLLOW_LINKS)) return;
            try (DataInputStream in = new DataInputStream(new BufferedInputStream(new FileInputStream(index)))) {
                int length = in.readInt();
                require(length > 0 && length <= MAX_ENVELOPE);
                byte[] bytes = new byte[length];
                in.readFully(bytes);
                Manifest saved = new Manifest(folder.getName(), null, new String(bytes, StandardCharsets.UTF_8), trustedKey);
                saved.updated = in.readLong();
                for (String hash : saved.blobs.keySet()) verified.put(hash, in.readLong());
                require(in.read() == -1);
                installed = saved;
            } catch (Exception invalid) {
                verified.clear(); // A damaged local index cannot authorize a project.
            }
        }

        // Timestamps are a private cache of previously verified bytes, never an authority
        // for file paths, MIME types, blob sizes, project identity or manifest content.
        void commit(Manifest next) throws Exception {
            next.updated = System.currentTimeMillis();
            atomic(index, out -> {
                out.writeInt(next.envelope.length);
                out.write(next.envelope);
                out.writeLong(next.updated);
                for (String hash : next.blobs.keySet()) out.writeLong(verified.get(hash));
            });
            installed = next;
        }

        boolean ready(Asset a) throws IOException {
            File file = blob(a);
            if (!Files.isRegularFile(file.toPath(), LinkOption.NOFOLLOW_LINKS)) return false;
            BasicFileAttributes stat = Files.readAttributes(file.toPath(), BasicFileAttributes.class, LinkOption.NOFOLLOW_LINKS);
            if (!stat.isRegularFile() || stat.size() != a.size) return false;
            long stamp = stat.lastModifiedTime().toMillis();
            Long trusted = verified.get(a.hash);
            if (trusted != null && trusted == stamp) return true;
            // Files left by a previous interrupted download are reused after verification.
            try (InputStream in = new FileInputStream(file)) {
                MessageDigest digest = MessageDigest.getInstance("SHA-256");
                byte[] buf = new byte[65536];
                int n;
                while ((n = in.read(buf)) != -1) digest.update(buf, 0, n);
                if (!a.hash.equals(hex(digest.digest()))) return false;
                verified.put(a.hash, stamp);
                return true;
            } catch (java.security.NoSuchAlgorithmException impossible) {
                throw new IOException(impossible);
            }
        }

        List<Asset> missing(Manifest m) throws IOException {
            List<Asset> missing = new ArrayList<>();
            for (Asset a : m.blobs.values()) if (!ready(a)) missing.add(a);
            return missing;
        }

        void checkActive() throws IOException {
            if (cancelled || Thread.currentThread().isInterrupted()) throw new InterruptedIOException("下载已取消。");
        }

        void download(Asset a, Downloader source, Progress progress, long before, long total) throws Exception {
            File file = blob(a);
            atomic(file, out -> {
                MessageDigest digest = MessageDigest.getInstance("SHA-256");
                try (InputStream in = source.open(a.path, a.hash)) {
                    byte[] buf = new byte[65536];
                    int n, count = 0;
                    while ((n = in.read(buf)) != -1) {
                        checkActive();
                        count += n;
                        if (count > a.size) throw new IOException("离线文件超出预期大小。");
                        out.write(buf, 0, n);
                        digest.update(buf, 0, n);
                        if (progress != null) progress.update(before + count, total);
                    }
                    if (count != a.size || !hex(digest.digest()).equals(a.hash)) {
                        throw new IOException("离线文件校验失败，请重试。");
                    }
                }
            });
            verified.put(a.hash, Files.getLastModifiedTime(file.toPath()).toMillis());
        }

        // Caller holds this slot's lock. Never prune an active reader or a staged blob.
        void collect() {
            Set<String> keep = new HashSet<>();
            if (installed != null) keep.addAll(installed.blobs.keySet());
            if (pending != null) keep.addAll(pending.blobs.keySet());
            for (Snapshot reader : readers) keep.addAll(reader.manifest.blobs.keySet());
            File[] files = folder.listFiles();
            if (files != null) {
                for (File file : files) {
                    String hash = file.getName();
                    if (!keep.contains(hash) && SHA.matcher(hash).matches()) {
                        verified.remove(hash);
                        file.delete();
                    }
                }
            }
            if (installed == null && pending == null && readers.isEmpty()) folder.delete();
        }
    }

    private final File root;
    private final String trustedKey;
    private final Map<String, Slot> slots = new ConcurrentHashMap<>();

    public OfflineStore(File filesDir) throws IOException {
        this(filesDir, BuildInfo.UPDATE_KEY);
    }

    OfflineStore(File filesDir, String trustedKey) throws IOException {
        require(trustedKey != null && !trustedKey.isEmpty());
        this.trustedKey = trustedKey;
        root = new File(filesDir, "qitai-offline");
        Files.createDirectories(root.toPath());
        require(Files.isDirectory(root.toPath(), LinkOption.NOFOLLOW_LINKS));
        File[] projects = root.listFiles();
        if (projects == null) throw new IOException("无法读取离线项目目录。");
        for (File folder : projects) {
            if (!ID.matcher(folder.getName()).matches()
                    || !Files.isDirectory(folder.toPath(), LinkOption.NOFOLLOW_LINKS)) continue;
            Slot slot = new Slot(folder);
            slot.restore(trustedKey);
            slots.put(folder.getName(), slot);
            File[] leftovers = folder.listFiles((dir, name) -> name.startsWith("write-") && name.endsWith(".part"));
            if (leftovers != null) for (File tmp : leftovers) tmp.delete();
        }
    }

    private Slot slot(String id) throws IOException {
        require(id != null && ID.matcher(id).matches());
        Slot slot = slots.computeIfAbsent(id, key -> new Slot(new File(root, key)));
        require(!Files.isSymbolicLink(slot.folder.toPath()));
        return slot;
    }

    public JSONArray list() {
        List<Manifest> items = new ArrayList<>();
        for (Slot slot : slots.values()) {
            Manifest m = slot.installed;
            if (m != null) items.add(m);
        }
        items.sort((a, b) -> Long.compare(b.updated, a.updated));
        JSONArray result = new JSONArray();
        try {
            for (Manifest m : items) {
                result.put(new JSONObject().put("id", m.id).put("name", m.name)
                        .put("port", m.port).put("size", m.size).put("updated", m.updated)
                        .put("project", m.entry.toLowerCase(Locale.ROOT).matches("[^/]+[.]html?")));
            }
        } catch (org.json.JSONException invalid) {
            throw new IllegalStateException(invalid);
        }
        return result;
    }

    private static long bytes(List<Asset> missing) {
        long sum = 0;
        for (Asset a : missing) sum += a.size;
        return sum;
    }

    public JSONObject inspect(String id, String nonce, String envelopeJson) throws Exception {
        require(nonce != null);
        Manifest next = new Manifest(id, nonce, envelopeJson, trustedKey);
        return new JSONObject().put("name", next.name).put("size", next.size)
                .put("missing", bytes(slot(id).missing(next)));
    }

    public void sync(String id, String nonce, String envelopeJson, Downloader source, Progress progress) throws Exception {
        require(nonce != null);
        Manifest next = new Manifest(id, nonce, envelopeJson, trustedKey);
        Slot slot = slot(id);
        synchronized (slot) {
            if (slot.pending != null) throw new IOException("该项目正在更新。");
            Files.createDirectories(slot.folder.toPath());
            require(Files.isDirectory(slot.folder.toPath(), LinkOption.NOFOLLOW_LINKS));
            slot.pending = next;
            slot.cancelled = false;
            slot.lastAttempt = System.currentTimeMillis();
        }
        boolean complete = false;
        try {
            List<Asset> missing = slot.missing(next);
            long total = bytes(missing), received = 0;
            if (progress != null) progress.update(0, total);
            if (missing.isEmpty() && next.same(slot.installed)) {
                // A crash after a previous commit may have left superseded blobs.
                complete = true;
                return;
            }
            // Discard leftovers from older attempts while keeping every reusable blob.
            synchronized (slot) { slot.collect(); }
            if (total + (4L << 20) > slot.folder.getUsableSpace()) {
                throw new IOException("手机可用空间不足，已保留原项目。");
            }
            for (Asset asset : missing) {
                slot.checkActive();
                slot.download(asset, source, progress, received, total);
                received += asset.size;
            }
            synchronized (slot) {
                slot.checkActive();
                slot.commit(next);
                complete = true;
            }
        } finally {
            synchronized (slot) {
                slot.pending = null;
                // On failure keep completed blobs. The next sync can resume at file granularity.
                if (complete || slot.cancelled) slot.collect();
            }
        }
    }

    /** For an explicit cancellation, retain the installed version and any open pages. */
    public void discardPartial(String id) throws IOException {
        Slot slot = slot(id);
        synchronized (slot) {
            if (slot.pending != null) slot.cancelled = true;
            slot.collect();
        }
    }

    /** Run on the worker at launch. Give interrupted first downloads a week to resume. */
    public void discardExpiredPartials() {
        long cutoff = System.currentTimeMillis() - 7L * 24 * 60 * 60 * 1000;
        for (Slot slot : slots.values()) {
            synchronized (slot) {
                if (slot.pending == null && slot.installed == null && !slot.index.exists()
                        && slot.lastAttempt > 0 && slot.lastAttempt < cutoff) slot.collect();
            }
        }
    }

    public void remove(String id) throws IOException {
        Slot slot = slot(id);
        synchronized (slot) {
            Files.deleteIfExists(slot.index.toPath());
            slot.installed = null;
            slot.cancelled = true;
            slot.collect();
        }
    }

    public Snapshot open(String id) throws IOException {
        Slot slot = slot(id);
        synchronized (slot) {
            if (slot.installed == null) throw new FileNotFoundException("未下载此项目。");
            Snapshot reader = new Snapshot(slot, slot.installed);
            slot.readers.add(reader);
            return reader;
        }
    }

    public static final class Snapshot implements Closeable {
        public final String id, name, entry;
        public final int port;
        private final Slot slot;
        private final Manifest manifest;
        private volatile boolean closed;
        private Snapshot(Slot slot, Manifest m) {
            this.slot = slot;
            manifest = m;
            id = m.id;
            name = m.name;
            port = m.port;
            entry = m.entry;
        }

        List<String> paths() { return new ArrayList<>(manifest.files.keySet()); }
        boolean singlePage() { return manifest.spa; }
        String checksum(String path) { return manifest.files.get(path).hash; }

        public String link(String path) {
            if (closed || path == null || !path.startsWith("/")) return null;
            return manifest.links.get(path.substring(1));
        }

        public Response request(String path, String range) throws IOException {
            if (closed) throw new IOException("项目已关闭。");
            Asset file = manifest.lookup(path);
            if (file == null) return new Response(404, "text/plain", null, 0);
            if (!slot.ready(file)) throw new IOException("离线资源损坏，请重新同步。");
            return streamResponse(slot.blob(file), file.mime, file.size, range);
        }

        @Override public void close() {
            synchronized (slot) {
                if (closed) return;
                closed = true;
                slot.readers.remove(this);
                if (manifest != slot.installed) slot.collect();
            }
        }
    }

    static Response streamResponse(File source, String mime, int size, String range) throws IOException {
        int start = 0, end = size - 1;
        boolean partial = range != null && !range.trim().isEmpty();
        if (partial) {
            Matcher m = RANGE.matcher(range.trim());
            try {
                if (!m.matches() || size == 0) throw new NumberFormatException();
                if (m.group(1).isEmpty()) {
                    long tail = Long.parseLong(m.group(2));
                    if (tail <= 0) throw new NumberFormatException();
                    start = (int) Math.max(0L, size - tail);
                } else {
                    start = Integer.parseInt(m.group(1));
                    if (!m.group(2).isEmpty()) end = (int) Math.min(end, Long.parseLong(m.group(2)));
                    if (start > end) throw new NumberFormatException();
                }
            } catch (NumberFormatException invalid) {
                Response res = new Response(416, mime, null, 0);
                res.headers.put("Content-Range", "bytes */" + size);
                return res;
            }
        }
        int count = end - start + 1;
        FileInputStream input = new FileInputStream(source);
        try {
            if (start > 0) input.getChannel().position(start);
            Response res = new Response(partial ? 206 : 200, mime, input, count);
            if (partial) res.headers.put("Content-Range", "bytes " + start + "-" + end + "/" + size);
            return res;
        } catch (IOException invalid) {
            input.close();
            throw invalid;
        }
    }

    public static final class Response {
        public final int status;
        public final String mime;
        public final Map<String, String> headers = new HashMap<>();
        public final InputStream body;

        private Response(int status, String mime, InputStream input, int count) {
            this.status = status;
            this.mime = mime;
            headers.put("Content-Length", Integer.toString(count));
            headers.put("Accept-Ranges", "bytes");
            headers.put("Cache-Control", "no-store");
            headers.put("X-Content-Type-Options", "nosniff");
            body = input == null ? new ByteArrayInputStream(new byte[0]) : new Limited(input, count);
        }
    }

    private static final class Limited extends FilterInputStream {
        int left;
        Limited(InputStream in, int size) { super(in); left = size; }
        @Override public int available() throws IOException { return Math.min(left, in.available()); }
        @Override public int read() throws IOException {
            if (left == 0) return -1;
            int value = in.read();
            if (value >= 0) left--;
            return value;
        }
        @Override public int read(byte[] buf) throws IOException {
            return read(buf, 0, buf.length);
        }
        @Override public int read(byte[] buf, int off, int len) throws IOException {
            if (len == 0) return 0;
            if (left == 0) return -1;
            int count = in.read(buf, off, Math.min(left, len));
            if (count > 0) left -= count;
            return count;
        }
        @Override public long skip(long amount) throws IOException {
            long skipped = in.skip(Math.min(left, Math.max(0L, amount)));
            left -= (int) skipped;
            return skipped;
        }
    }
}

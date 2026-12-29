package cn.qitai.hub;

import android.app.AlertDialog;
import android.content.Intent;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.webkit.URLUtil;
import android.webkit.WebMessage;
import android.webkit.WebMessagePort;
import android.webkit.WebView;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.Predicate;
import org.json.JSONObject;

/** One visible WebView can offer one download. No JS interface, native HTTP or storage permission.
 * Only a user-chosen SAF output receives bytes from this specific document's port. */
final class ProjectDownloads {
    private static final int PICK = 3172;
    private static final int IDLE=0, ASK=1, READING=2, STREAMING=3, PICKING=4, WRITING=5;
    private final Screen activity;
    private final WebView view;
    private final Predicate<String> allowed;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private final Runnable timeout = () -> fail("下载超时，请重试。");
    private WebMessagePort port;
    private AlertDialog prompt;
    private String origin, suggestion;
    private int state, generation, size, received;
    private File pending;
    private DownloadRules file;
    private boolean picker;
    private long lastPrompt;

    ProjectDownloads(Screen activity, Predicate<String> allowed) {
        this.activity=activity;
        this.view=activity.page;
        this.allowed=allowed;
        view.setDownloadListener((url, agent, disposition, mime, length) -> {
            if (!active() || state != IDLE || picker) return;
            boolean blob = url != null && url.startsWith("blob:");
            if (!DownloadRules.sameOrigin(origin, blob ? url.substring(5) : url)) {
                activity.toast("只能保存当前项目中的文件。");
                return;
            }
            if (length > DownloadRules.MAX) { activity.toast("单个文件最大 32 MiB。"); return; }
            try {
                send(new JSONObject().put("op","link").put("url",url)
                        .put("name",URLUtil.guessFileName(url,disposition,mime)).put("type",mime).toString());
            } catch (Exception failed) { fail("无法读取下载信息。"); }
        });
    }

    private boolean active() {
        return port != null && !activity.isFinishing() && !activity.isDestroyed()
                && allowed.test(origin) && DownloadRules.sameOrigin(origin, view.getUrl());
    }

    void ready(String url) {
        if (port != null || url == null || !url.equals(view.getUrl())) return;
        Uri page = Uri.parse(url);
        final String source = page.getScheme()+"://"+page.getEncodedAuthority();
        if (!DownloadRules.sameOrigin(source, url) || !allowed.test(source)) return;
        int epoch = generation;
        try (InputStream in = activity.getResources().openRawResource(R.raw.project_download);
             ByteArrayOutputStream code = new ByteArrayOutputStream()) {
            byte[] buf = new byte[4096];
            for (int n; (n=in.read(buf)) >= 0;) code.write(buf,0,n);
            view.evaluateJavascript(new String(code.toByteArray(), StandardCharsets.UTF_8), ignored -> {
                if (epoch != generation || port != null || activity.isFinishing() || activity.isDestroyed()
                        || !DownloadRules.sameOrigin(source,view.getUrl()) || !allowed.test(source)) return;
                try {
                    WebMessagePort[] pair = view.createWebMessageChannel();
                    port = pair[0];
                    origin = source;
                    port.setWebMessageCallback(new WebMessagePort.WebMessageCallback() {
                        @Override public void onMessage(WebMessagePort from, WebMessage message) {
                            if (from != port || !active()) return;
                            try { receive(message.getData()); }
                            catch (Exception invalid) { fail("文件格式或大小无效，未保存。"); }
                        }
                    });
                    view.postWebMessage(new WebMessage("qitai-project-download",
                            new WebMessagePort[]{pair[1]}),Uri.parse(source));
                } catch (RuntimeException unavailable) { reset(); }
            });
        } catch (IOException | RuntimeException unavailable) { reset(); }
    }

    private void receive(String input) throws Exception {
        if (input == null || state == PICKING || state == WRITING) return;
        if (input.startsWith(":")) {
            if (state != STREAMING || input.length() > DownloadRules.CHUNK*4/3+1) throw new IOException();
            byte[] chunk = Base64.getDecoder().decode(input.substring(1));
            if (chunk.length != Math.min(DownloadRules.CHUNK, size-received) || chunk.length == 0)
                throw new IOException();
            int epoch = generation;
            File tmp = pending;
            state = READING;
            io.execute(() -> {
                try (OutputStream out = new FileOutputStream(tmp,true)) { out.write(chunk); }
                catch (IOException problem) {
                    ui.post(() -> { if (epoch==generation) fail("临时空间不足，未保存。"); });
                    return;
                }
                ui.post(() -> {
                    if (generation!=epoch || !active()) return;
                    received += chunk.length;
                    if (received == size) choose();
                    else next();
                });
            });
            return;
        }
        if (input.length() > 4096) throw new IOException();
        JSONObject message = new JSONObject(input);
        switch (message.getString("op")) {
            case "offer":
                if (state != IDLE || picker || !view.hasWindowFocus()
                        || android.os.SystemClock.uptimeMillis() - lastPrompt < 800) {
                    if (state == IDLE) send("{\"op\":\"cancel\"}");
                    return;
                }
                suggestion = message.optString("name","");
                DownloadRules proposal = DownloadRules.file(suggestion,message.optString("type",""));
                if (proposal == null && !suggestion.isEmpty() && suggestion.contains(".")) {
                    fail("暂不支持保存这种文件类型。"); return;
                }
                lastPrompt = android.os.SystemClock.uptimeMillis();
                state = ASK;
                String display = proposal == null ? "由项目生成的文件" : proposal.name;
                prompt = new AlertDialog.Builder(activity).setTitle("保存到手机？")
                        .setMessage(display + "\n\n只保存你主动下载的文件。单个文件最大 32 MiB，下一步可选择保存位置。")
                        .setNegativeButton("取消",(d,w) -> cancel())
                        .setOnCancelListener(d -> cancel())
                        .setPositiveButton("继续保存",(d,w) -> {
                            if (state != ASK || !active()) { cancel(); return; }
                            state = READING;
                            waitForChunk();
                            send("{\"op\":\"start\"}");
                        }).show();
                break;
            case "ready":
                if (state != READING || pending != null) throw new IOException();
                file = DownloadRules.file(suggestion,message.getString("type"));
                long length = message.getLong("size");
                if (file == null || length <= 0 || length > DownloadRules.MAX) throw new IOException();
                size = (int)length;
                received = 0;
                pending = File.createTempFile("export-",".part",activity.getCacheDir());
                next();
                break;
            case "error":
                if ("size".equals(message.optString("reason"))) fail("文件为空或超过 32 MiB。");
                else if ("origin".equals(message.optString("reason"))) fail("只能保存当前项目中的文件。");
                else fail("未能取得文件，请重新生成或检查连接。");
                break;
            default: throw new IOException();
        }
    }

    private void next() {
        state = STREAMING;
        waitForChunk();
        send("{\"op\":\"next\"}");
    }

    private void waitForChunk() {
        ui.removeCallbacks(timeout);
        ui.postDelayed(timeout,30000);
    }

    private void send(String value) {
        try { if (port != null) port.postMessage(new WebMessage(value)); }
        catch (RuntimeException closed) { reset(); }
    }

    private void choose() {
        ui.removeCallbacks(timeout);
        if (pending.length() != size) { fail("文件未完整下载。"); return; }
        Intent save = new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                .setType(file.mime).putExtra(Intent.EXTRA_TITLE,file.name).putExtra(Intent.EXTRA_LOCAL_ONLY,true);
        state = PICKING;
        picker = true;
        try { activity.startActivityForResult(save,PICK); }
        catch (RuntimeException unavailable) {
            picker=false;
            fail("找不到可用的系统文件选择器。");
        }
    }

    void result(int request, int result, Intent data) {
        if (request != PICK || !picker) return;
        picker = false;
        if (state != PICKING || result != Screen.RESULT_OK || data == null || !active()) {
            cancel(); return;
        }
        Uri uri = data.getData();
        if (uri == null || !"content".equals(uri.getScheme()) || uri.getAuthority()==null ||
                uri.getAuthority().startsWith(activity.getPackageName()+".") ||
                (data.getFlags() & Intent.FLAG_GRANT_WRITE_URI_PERMISSION)==0) {
            fail("保存位置不可写，请重新选择。"); return;
        }
        File source = pending;
        pending = null;
        state = WRITING;
        int epoch = generation;
        io.execute(() -> {
            boolean ok = false;
            try (InputStream in = new FileInputStream(source);
                 OutputStream out = activity.getContentResolver().openOutputStream(uri,"w")) {
                if (out == null) throw new IOException();
                byte[] buffer = new byte[32768];
                for (int n; (n=in.read(buffer)) >= 0;) out.write(buffer,0,n);
                ok = true;
            } catch (IOException | RuntimeException failure) { ok=false; }
            finally { source.delete(); }
            final boolean success = ok;
            ui.post(() -> {
                if (epoch != generation) return;
                cancel();
                activity.toast(success ? "文件已保存。" : "保存失败，请检查剩余空间和保存位置。");
            });
        });
    }

    private void fail(String message) {
        cancel();
        activity.toast(message);
    }

    private void cancel() {
        generation++;
        ui.removeCallbacks(timeout);
        if (prompt != null) { prompt.dismiss(); prompt = null; }
        if (pending != null) {
            File tmp = pending;
            pending = null;
            io.execute(tmp::delete);
        }
        state=IDLE;
        send("{\"op\":\"cancel\"}");
    }

    void reset() {
        WebMessagePort previous = port;
        port = null;
        if (previous != null) {
            try { previous.close(); } catch (RuntimeException alreadyClosed) { }
        }
        cancel();
    }

    void close() {
        reset();
        io.shutdown();
    }
}

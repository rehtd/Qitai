package cn.qitai.hub;

import android.content.Context;
import android.content.SharedPreferences;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;

/** Pairing stays on private IPv4. An opt-in HTTPS inbox uses its own credentials. */
final class HubApi {
    private static BundleStore singleton;
    private static String channel;
    static String source(SharedPreferences prefs){
        if(!BuildInfo.UNIVERSAL)return "pc";
        String source=prefs.getString("uiSource","builtin");
        if("publisher".equals(source)&&!BuildInfo.FEED_KEY.isEmpty())return source;
        if("pc".equals(source)&&prefs.contains("serverKey"))return source;
        return "builtin";
    }
    static synchronized BundleStore store(Context context) throws IOException {
        SharedPreferences prefs=prefs(context);
        String source=source(prefs);
        String pin="pc".equals(source)?prefs.getString("serverKey",""):
                "publisher".equals(source)?BuildInfo.FEED_KEY:"";
        String identity=source+pin;
        if(!identity.equals(channel))singleton=null;
        if (singleton == null) {
            BundleStore fresh = BuildInfo.UNIVERSAL?new BundleStore(context.getFilesDir(),pin,true)
                    :new BundleStore(context.getFilesDir());
            fresh.installBuiltin(context.getAssets().open("builtin.zip"));
            singleton = fresh;
            channel=identity;
        }
        return singleton;
    }

    static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences("qitai", Context.MODE_PRIVATE);
    }

    static String origin(String text) throws IOException {
        return ConnectionHints.origin(text);
    }

    static final class Unpaired extends IOException {
        Unpaired() { super("设备已断开，请重新配对。"); }
    }

    final String base, token;
    private volatile HttpURLConnection current;
    private volatile boolean cancelled;
    HubApi(String address, String device) throws IOException {
        base=origin(address);
        token=device;
    }

    private HubApi(URI relay,String secret){
        base=relay.toASCIIString();
        token=secret;
    }

    static HubApi relay(String address,String secret) throws Exception {
        if(!secret.matches("[A-Za-z0-9_-]{20,256}"))throw new IOException("请填写云端设备令牌。");
        return new HubApi(InboxStore.relay(address),secret);
    }

    JSONObject inbox(String action,JSONObject request) throws Exception {
        if(!action.equals("sync") && !action.equals("update"))throw new IOException();
        byte[] result=post("inbox/"+action,request,7*1024*1024,15000);
        if(result==null)throw new IOException();
        return new JSONObject(new String(result,StandardCharsets.UTF_8));
    }

    InputStream attachment(String id,String sha) throws Exception {
        InputStream input=stream("inbox/file",new JSONObject().put("id",id).put("sha256",sha),
                InboxStore.FILE_LIMIT,18000);
        if(input==null)throw new IOException();
        return input;
    }

    boolean cancelled(){return cancelled;}

    void cancel() {
        cancelled=true;
        HttpURLConnection request=current;
        if (request!=null) request.disconnect();
    }

    private InputStream stream(String path, JSONObject data, int limit, int timeout) throws Exception {
        HttpURLConnection conn=(HttpURLConnection)new URL(base+"/api/"+path).openConnection();
        current=conn;
        boolean handedOff=false;
        try {
            if (cancelled) throw new InterruptedIOException();
            conn.setConnectTimeout("mobile/probe".equals(path) ? 2200 : 5000);
            conn.setReadTimeout(timeout);
            conn.setInstanceFollowRedirects(false);
            conn.setUseCaches(false);
            conn.setRequestMethod("POST");
            // The pre-pairing proof must be independent of old long-poll sockets.
            boolean exact=path.equals("offline/manifest")||path.equals("mobile/identity");
            if(exact)conn.setRequestProperty("Connection","close");
            conn.setRequestProperty("X-Qitai","1");
            conn.setRequestProperty("Content-Type","application/json");
            conn.setRequestProperty("Accept-Encoding","identity");
            conn.setRequestProperty("User-Agent","Qitai/2 Android");
            if (!token.isEmpty()) conn.setRequestProperty("X-Device",token);
            conn.setDoOutput(true);
            byte[] body=data.toString().getBytes(StandardCharsets.UTF_8);
            conn.setFixedLengthStreamingMode(body.length);
            try (OutputStream output=conn.getOutputStream()) { output.write(body); }
            int status=conn.getResponseCode();
            if ("mobile/probe".equals(path) && (status==401 || status==403 || status==404))
                throw new IOException("电脑未开启手机访问或不支持诊断，请检查共享设置和栖台版本。");
            if ("mobile/identity".equals(path) && status==410)
                throw new IOException("配对码已失效，请在电脑的「连接手机」中重新生成。");
            if ("mobile/identity".equals(path) && (status==401 || status==404 || status==403))
                throw new IOException("暂时无法验证电脑身份。请升级到栖台 1.7 或更新版本，再生成配对码。");
            if (status==401) throw new Unpaired();
            if ("mobile/routes".equals(path) && (status==403 || status==404))throw new LegacyServer();
            if (status==404 && path.equals("inbox/update"))throw new FileNotFoundException();
            if (status==204) return null;
            if (status!=200) {
                if (path.startsWith("offline/")) {
                    if (status==400) {
                        try (InputStream in=conn.getErrorStream()) {
                            if (in!=null) {
                                String reason=new JSONObject(new String(read(in,1024), StandardCharsets.UTF_8)).optString("error");
                                if (!reason.isEmpty() && reason.length()<160) throw new OfflineError(reason);
                            }
                        } catch (OfflineError ex) {throw ex;} catch (Exception ignored) {}
                    }
                    throw new OfflineError("电脑暂时无法提供离线文件，请检查共享设置和栖台版本。");
                }
                throw new IOException("pair".equals(path) ? "配对码不正确或已过期，请在电脑上重新生成。" : "暂时无法获取此版本。");
            }
            if (conn.getContentLengthLong()>limit) throw new IOException("下载文件超过限制。");
            // Some Android HTTP stacks report EOF rather than throwing on a
            // partial fixed-length response. Reject a short proof or manifest before parsing.
            final long expected=exact ? conn.getContentLengthLong() : -1;
            InputStream input=conn.getInputStream();
            handedOff=true;
            return new FilterInputStream(input) {
                private long received;
                @Override public int read(byte[] b,int off,int len) throws IOException {
                    if (cancelled) throw new InterruptedIOException();
                    int count=super.read(b,off,len);
                    if(count<0 && received<expected)throw new EOFException();
                    if(count>0)received+=count;
                    return count;
                }
                @Override public void close() throws IOException {
                    try {super.close();}
                    finally {current=null;conn.disconnect();}
                }
            };
        } finally {
            if (!handedOff) {current=null;conn.disconnect();}
        }
    }

    static final class OfflineError extends IOException {
        OfflineError(String message) {super(message);}
    }

    private byte[] read(InputStream in,int limit) throws IOException {
        ByteArrayOutputStream out=new ByteArrayOutputStream();
        byte[] block=new byte[16384];
        int n;
        while ((n=in.read(block))!=-1) {
            if (cancelled) throw new InterruptedIOException();
            if (out.size()+n>limit) throw new IOException("下载文件超过限制。");
            out.write(block,0,n);
        }
        return out.toByteArray();
    }

    private byte[] post(String path, JSONObject data, int limit, int timeout) throws Exception {
        try (InputStream input=stream(path,data,limit,timeout)) {
            return input==null ? null : read(input,limit);
        }
    }

    String projectManifest(String id,String nonce,boolean extended) throws Exception {
        JSONObject query=new JSONObject().put("id",id).put("nonce",nonce);
        byte[] result=post("offline/manifest",query,3*1024*1024,extended?90000:18000);
        if(result==null || result.length==0)throw new EOFException("未收到离线项目清单。");
        String body=new String(result,StandardCharsets.UTF_8);
        // A proxy may terminate a chunked response cleanly with only part of the JSON.
        // Signature, nonce, schema and file checks still belong to OfflineStore.
        if(!body.trim().endsWith("}"))throw new EOFException("离线项目清单不完整。");
        return body;
    }

    InputStream projectFile(String id,String path,String sha) throws Exception {
        JSONObject query=new JSONObject().put("id",id).put("path",path).put("sha256",sha);
        InputStream input=stream("offline/file",query,256*1024*1024,35000);
        if(input==null) throw new IOException("未收到离线文件。");
        return input;
    }

    PairingIdentity identity(String pinnedKey) throws Exception {
        if(!token.isEmpty())throw new IOException("请从配对页面验证电脑身份。");
        // Only the unauthenticated, read-only challenge can retry. Never replay
        // a pairing code, an HTTP denial or a proof that failed verification.
        for(int attempt=0;;attempt++){
            if(cancelled)throw new InterruptedIOException();
            String nonce=java.util.UUID.randomUUID().toString().replace("-","");
            byte[] proof;
            try{
                proof=post("mobile/identity",new JSONObject().put("nonce",nonce),4096,5000);
            }catch(SocketTimeoutException|SocketException|EOFException|ProtocolException interrupted){
                if(attempt!=0||cancelled)throw interrupted;
                Thread.sleep(250);
                continue;
            }
            if(proof==null)throw new IOException("未收到电脑身份，请检查电脑版本。");
            return PairingIdentity.verify(new String(proof,StandardCharsets.UTF_8),nonce,pinnedKey);
        }
    }

    PairingIdentity probe(String pinnedKey) throws Exception {
        if(!token.isEmpty() || pinnedKey.isEmpty())throw new IOException("尚未绑定电脑，请先配对。");
        String nonce=java.util.UUID.randomUUID().toString().replace("-","");
        byte[] proof=post("mobile/probe",new JSONObject().put("nonce",nonce),4096,3000);
        if(proof==null)throw new IOException("未收到电脑身份。");
        return PairingIdentity.probe(new String(proof,StandardCharsets.UTF_8),nonce,pinnedKey,base);
    }

    /** Route metadata is a hint only. Never use it to skip a fresh identity probe. */
    JSONObject routes() throws Exception {
        if(token.isEmpty())throw new IOException();
        byte[] response;
        try {
            response=post("mobile/routes",new JSONObject(),32768,3200);
        } catch(LegacyServer old) {
            response=post("state",new JSONObject(),2*1024*1024,4000);
        }
        if(response==null)throw new IOException();
        return new JSONObject(new String(response,StandardCharsets.UTF_8));
    }

    private static final class LegacyServer extends IOException {}

    JSONObject open(String id) throws Exception {
        if(token.isEmpty() || id==null || !id.matches("[0-9a-f]{16}"))throw new IOException();
        byte[] result=post("open",new JSONObject().put("id",id),32768,35000);
        if(result==null)throw new IOException("没有收到项目入口。");
        return new JSONObject(new String(result,StandardCharsets.UTF_8));
    }

    JSONObject checkUpdate() throws Exception {
        if(!BuildInfo.UNIVERSAL || token.isEmpty())throw new IOException("请先配对。");
        JSONObject request=new JSONObject().put("version",BuildInfo.UNIVERSAL_VERSION);
        byte[] result=post("mobile/check-update",request,8192,16000);
        if(result==null)throw new IOException("未收到版本信息。");
        return new JSONObject(new String(result,StandardCharsets.UTF_8));
    }

    void validatePair(PairingIdentity server) throws Exception {
        JSONObject query=new JSONObject().put("version",0).put("active",0).put("wait",false)
                .put("universal",true).put("appVersion",BuildInfo.UNIVERSAL_VERSION);
        byte[] response=post("mobile/watch",query,65536,8500);
        if(response==null)throw new IOException("电脑没有返回签名。");
        server.verifyRelease(new String(response,StandardCharsets.UTF_8));
    }

    String pair(String code) throws Exception {
        byte[] b=post("pair",new JSONObject().put("code",code),4096,6500);
        String secret=new JSONObject(new String(b,StandardCharsets.UTF_8)).getString("token");
        if(!secret.matches("[a-zA-Z0-9_-]{40,50}")) throw new IOException("无效的配对结果");
        return secret;
    }

    BundleStore.Release release(int highest,int active,boolean wait) throws Exception {
        JSONObject query=new JSONObject().put("version",highest).put("active",active).put("wait",wait);
        byte[] b=post("mobile/watch",query,65536,wait?32000:8500);
        return b==null ? null : BundleStore.verify(new String(b,StandardCharsets.UTF_8));
    }

    BundleStore.Release check(BundleStore local,boolean wait) throws Exception {
        if(!local.enabled())return null;
        JSONObject query=new JSONObject().put("version",local.wire(local.highest()))
            .put("active",local.wire(local.active())).put("wait",wait)
            .put("client",BuildInfo.UNIVERSAL?"unified":"legacy").put("appVersion",BuildInfo.SHELL_NAME);
        byte[] envelope=post("mobile/watch",query,65536,wait?32000:8500);
        if(envelope==null)return null;
        BundleStore.Release info=local.authenticate(new String(envelope,StandardCharsets.UTF_8));
        if (info==null || info.version<=local.highest()) return null;
        byte[] bytes=post("mobile/package",new JSONObject().put("version",local.wire(info.version)),info.size,18000);
        if (bytes==null || cancelled) throw new InterruptedIOException();
        synchronized(local) {
            if (cancelled || info.version<=local.highest()) return null;
            local.stage(info,bytes);
        }
        return local.pending()!=0?info:null;
    }

    static HubApi feedClient() throws IOException {
        if(!BuildInfo.UNIVERSAL||BuildInfo.FEED.isEmpty()||BuildInfo.FEED_KEY.isEmpty())throw new IOException();
        return new HubApi(URI.create(BuildInfo.FEED),"");
    }

    /** Never send a device credential or follow a redirect to the optional publisher. */
    private byte[] fetch(String name,int limit) throws Exception {
        if(BuildInfo.FEED.isEmpty() || cancelled)throw new InterruptedIOException();
        HttpURLConnection connection=(HttpURLConnection)new URL(BuildInfo.FEED+"/"+name).openConnection();
        current=connection;
        try{
            connection.setInstanceFollowRedirects(false);
            connection.setConnectTimeout(6000);connection.setReadTimeout(18000);
            connection.setUseCaches(false);
            if(!"https".equals(connection.getURL().getProtocol()) || connection.getResponseCode()!=200 ||
                    connection.getContentLengthLong()>limit)throw new IOException();
            try(InputStream in=connection.getInputStream()){return read(in,limit);}
        } finally {connection.disconnect();current=null;}
    }
    BundleStore.Release publisher(BundleStore local) throws Exception {
        BundleStore.Release info=local.authenticate(new String(fetch("latest.json",65536),StandardCharsets.UTF_8));
        if(!local.newerPublisher(info,BuildInfo.FEED_FLOOR))return null;
        byte[] bytes=fetch(info.sha256+".zip",info.size);
        synchronized(local){
            if(cancelled || !local.newerPublisher(info,BuildInfo.FEED_FLOOR))return null;
            local.stage(info,bytes);
        }
        return local.pending()!=0?info:null;
    }
}

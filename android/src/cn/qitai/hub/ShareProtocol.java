package cn.qitai.hub;

import org.json.JSONArray;
import org.json.JSONObject;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.interfaces.ECPublicKey;
import java.security.spec.X509EncodedKeySpec;
import java.text.Normalizer;
import java.util.*;
import java.util.regex.*;

/** Strict v1 share protocol. This client never reads a paired device token or an update key. */
final class ShareProtocol {
    static final int BUFFER=128*1024, MAX=4*1024*1024;
    static final String HASH="[a-f0-9]{64}", TOKEN="[a-zA-Z0-9_-]{43}";
    static final Pattern LINK=Pattern.compile("(https?://[a-z0-9.:-]+)/s/([0-9a-f]{24})#("+TOKEN+")");
    private static final Pattern HOST=Pattern.compile("(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?");
    private static final Pattern BAD=Pattern.compile("[\\x00-\\x1f<>:\"|?*\\\\\\x7f\\u202a-\\u202e\\u2066-\\u2069]");
    private static final Pattern RESERVED=Pattern.compile("(con|prn|aux|nul|clock\\$|conin\\$|conout\\$|com[0-9]|lpt[0-9])( *\\..*)?");
    static final String[] META={"work","title","author","description","license","revision","kind","note","created","entry"};
    private static final String WEB=" html htm css js mjs json webmanifest wasm txt vtt jpg jpeg bmp png webp svg gif apng avif ico mp3 wav ogg oga m4a aac opus flac mp4 webm m4v mov ogv pdf woff2 woff ttf otf eot csv tsv glb gltf geojson topojson bin ktx2 data m3u8 m4s ";
    final String base, work, secret, id;
    long checkedExpiry;
    boolean checkedDownload;

    static class Invalid extends IOException { Invalid(String msg){super(msg);} }
    static final class Gone extends Invalid { Gone(){super("来源已过期或撤销，原有副本仍保留。");} }
    static void require(boolean ok,String message) throws Invalid {
        if(!ok)throw new Invalid(message);
    }
    static void valid(boolean ok) throws Invalid {require(ok,"分享内容不完整或格式不受支持。");}
    static void running() throws InterruptedIOException {
        if(Thread.currentThread().isInterrupted())throw new InterruptedIOException();
    }
    static String hex(byte[] bytes){
        StringBuilder out=new StringBuilder(bytes.length*2);
        for(byte b:bytes)out.append("0123456789abcdef".charAt((b>>>4)&15)).append("0123456789abcdef".charAt(b&15));
        return out.toString();
    }
    static String hash(byte[] bytes) throws Exception {
        return hex(MessageDigest.getInstance("SHA-256").digest(bytes));
    }
    static String digest(String value) throws Exception {return hash(value.getBytes(StandardCharsets.UTF_8));}
    static String fingerprint(String key) throws Exception {
        return hash(decode(key,256)).substring(0,20).toUpperCase(Locale.ROOT);
    }
    private static byte[] decode(String raw,int max) throws Exception {
        valid(raw.length()<=2*max+8);
        byte[] data=Base64.getDecoder().decode(raw);
        valid(data.length<=max);
        return data;
    }
    static byte[] read(InputStream in,int max) throws Exception {
        ByteArrayOutputStream out=new ByteArrayOutputStream();
        byte[] buf=new byte[16384];
        for(int n;(n=in.read(buf))!=-1;){
            running();
            require(out.size()+n<=max,"接收数据超过安全上限。");
            out.write(buf,0,n);
        }
        return out.toByteArray();
    }
    // Only a complete, unique, standalone link. Parsing here must not resolve a host.
    static String extract(CharSequence value){
        if(value==null||value.length()==0||value.length()>4096)return "";
        String text=value.toString(),link="";
        Matcher m=LINK.matcher(text);
        while(m.find()){
            if(m.start()>0){
                char c=text.charAt(m.start()-1);
                if(!Character.isWhitespace(c)&&!Character.isSpaceChar(c)&&"「『【（(<［[\"'：，。；“‘".indexOf(c)<0)continue;
            }
            if(m.end()<text.length()){
                char c=text.charAt(m.end());
                boolean dot=c=='.'&&(m.end()+1==text.length()||Character.isWhitespace(text.charAt(m.end()+1)));
                if(!dot&&!Character.isWhitespace(c)&&!Character.isSpaceChar(c)&&"」』】）)>］]\"'，。；！？、,;!”’".indexOf(c)<0)continue;
            }
            String item=m.group();
            try{new ShareProtocol(item);}catch(Exception malformed){continue;}
            if(!link.isEmpty()&&!item.equals(link))return "";
            link=item;
        }
        return link;
    }
    static boolean privateIP(String host){
        if(!host.matches("(?:[0-9]{1,3}\\.){3}[0-9]{1,3}"))return false;
        String[] parts=host.split("\\.");
        for(String s:parts)if(Integer.parseInt(s)>255||(s.length()>1&&s.startsWith("0")))return false;
        int a=Integer.parseInt(parts[0]),b=Integer.parseInt(parts[1]);
        return a==10||a==172&&b>=16&&b<=31||a==192&&b==168||a==100&&b>=64&&b<=127||host.equals("127.0.0.1");
    }
    ShareProtocol(String raw) throws Exception {
        String error="请输入完整的栖台分享链接，包括井号后的内容。";
        require(raw!=null&&raw.length()<=1024,error);
        Matcher match=LINK.matcher(raw.trim());
        require(match.matches(),error);
        base=match.group(1);work=match.group(2);secret=match.group(3);
        URI uri=new URI(base);
        int port=uri.getPort();
        String host=uri.getHost();
        require(host!=null&&host.length()<=240&&port<=65535&&
            base.equals(uri.getScheme()+"://"+host+(port<0?"":":"+port)),error);
        if(base.startsWith("http:")){
            require(privateIP(host)&&port>=1024,"仅受信任的私网 IPv4 地址和端口可以使用 HTTP。");
        }else{
            require(HOST.matcher(host).matches()&&host.substring(host.lastIndexOf('.')+1).matches(".*[a-z].*")
                    &&(port<0||port==443||port>=1024),"公网链接须使用有效的 HTTPS 站点。");
        }
        id=digest(base+"/s/"+work).substring(0,16);
    }
    private static void checkAddress(URL url) throws Exception {
        if(!"https".equals(url.getProtocol()))return;
        for(InetAddress a:InetAddress.getAllByName(url.getHost())){
            byte[] b=a.getAddress();
            boolean local=a.isAnyLocalAddress()||a.isLoopbackAddress()||a.isLinkLocalAddress()||
                    a.isSiteLocalAddress()||a.isMulticastAddress()||privateIP(a.getHostAddress())||
                    (b.length==16&&(b[0]&254)==252)||(b.length==4&&((b[0]&255)==0||(b[0]&255)>=224));
            require(!local,"公网分享域名指向本地地址，已停止连接。");
        }
    }
    private HttpURLConnection connect(String suffix,String session,JSONObject body) throws Exception {
        return connect(suffix,session,body,0);
    }
    private HttpURLConnection connect(String suffix,String session,JSONObject body,long offset) throws Exception {
        running();
        URL url=new URI(base+"/s/"+work+"/"+suffix).toURL();
        checkAddress(url);
        HttpURLConnection c=(HttpURLConnection)url.openConnection(Proxy.NO_PROXY);
        try{
            c.setUseCaches(false);
            c.setInstanceFollowRedirects(false);
            c.setConnectTimeout(7500);c.setReadTimeout(35000);
            c.setRequestProperty("X-Qitai-Share","1");
            c.setRequestProperty("Accept-Encoding","identity");
            if(offset>0)c.setRequestProperty("Range","bytes="+offset+"-");
            if(!session.isEmpty()){
                valid(session.matches(TOKEN));
                c.setRequestProperty("Authorization","Bearer "+session);
            }
            if(body!=null){
                byte[] bytes=body.toString().getBytes(StandardCharsets.UTF_8);
                c.setRequestMethod("POST");c.setDoOutput(true);
                c.setRequestProperty("Content-Type","application/json");
                c.setFixedLengthStreamingMode(bytes.length);
                try(OutputStream out=c.getOutputStream()){out.write(bytes);}
            }
            int status=c.getResponseCode();
            if(status==401||status==403||status==410)throw new Gone();
            require(status!=429,"访问次数或流量已达上限，请稍后再试。");
            require(status!=409,"发布版本已变化，请重新检查。");
            require(status!=400||body==null,suffix.equals("nearby")?"取件码错误或已失效，请向发送方确认。":"链接、密码或访问名额无效，请向作者确认。");
            require((status==200||offset>0&&status==206)&&c.getContentEncoding()==null,"分享站未返回所需内容，已保留原副本。");
            return c;
        }catch(Exception e){c.disconnect();throw e;}
    }
    private JSONObject json(String suffix,String session,JSONObject data) throws Exception {
        HttpURLConnection c=connect(suffix,session,data);
        try(InputStream in=c.getInputStream()){
            valid(c.getContentType()!=null&&c.getContentType().startsWith("application/json"));
            return new JSONObject(new String(read(in,MAX),StandardCharsets.UTF_8));
        }finally{c.disconnect();}
    }
    static String nearby(String base,String work,String pin) throws Exception {
        valid(pin.matches("[0-9]{8}"));
        String prefix=base+"/s/"+work+"#";
        ShareProtocol api=new ShareProtocol(prefix+"0000000000000000000000000000000000000000000");
        String token=api.json("nearby","",new JSONObject().put("pin",pin)).getString("secret");
        valid(token.matches(TOKEN));
        return prefix+token;
    }
    String enter(String password,String previous) throws Exception {
        valid(password.length()<=64);
        String value=json("enter",previous,new JSONObject().put("secret",secret).put("password",password)).getString("session");
        valid(value.matches(TOKEN));
        return value;
    }
    JSONObject fetch(String session,String pin,String known,int minimum) throws Exception {
        valid(known.isEmpty()||known.matches(HASH));
        JSONObject result=json(known.isEmpty()?"info":"info?known="+known,session,null);
        JSONObject policy=result.getJSONObject("policy");
        for(String key:new String[]{"download","follow","password"})valid(policy.get(key) instanceof Boolean);
        checkedDownload=policy.getBoolean("download");
        integer(policy,"slots",0,10000);checkedExpiry=integer(policy,"expires",0,4102444800L);
        int revision=(int)integer(result,"revision",1,10000000);
        String current=result.getString("hash");
        valid(current.matches(HASH));
        if(known.equals(current)&&revision==minimum)return null;
        require(revision>minimum,"版本回退或冲突，保留本机记录。");
        JSONObject info=verify(result.getJSONObject("package"),work,pin,current);
        valid(revision==info.getInt("revision"));
        return result.put("info",info);
    }
    interface Bytes {
        void update(long n);
        default void retry(int attempt,String reason) {}
    }
    // A suspended network can take over a minute to come back, especially when
    // changing between Wi-Fi and VPN. Cap both a single outage and the whole job.
    static final int RETRIES=6;
    private int retriesLeft=24;
    private static boolean temporary(IOException e){
        return e instanceof SocketTimeoutException || e instanceof SocketException || e instanceof EOFException
                || e instanceof UnknownHostException || e instanceof ProtocolException;
    }

    /** Retry only an idempotent file fetch under the original version and session.
     * Never retry changed access, invalid signatures, bad ranges, disk errors or cancellation. */
    long download(String session,String hash,int index,JSONObject row,File dst,File part,Bytes progress) throws Exception {
        long size=row.getLong("size"),counted=0;
        for(int attempt=0;;attempt++){
            running();
            long start=part.length();
            final long previous=counted;
            try{
                long amount=downloadOnce(session,hash,index,row,dst,part,n->progress.update(Math.min(size,previous+n)));
                return Math.min(size,counted+amount);
            }catch(IOException error){
                running();
                if(dst.exists() || !temporary(error))throw error;
                if(attempt>=RETRIES || retriesLeft<=0)
                    throw new Invalid("网络中断，已保留下载进度。请确认原分享仍在线，再次保存可续传。");
                retriesLeft--;
                counted+=Math.max(0,part.length()-start);
                progress.retry(attempt+1,error.getClass().getSimpleName());
                try{Thread.sleep(500L<<attempt);}
                catch(InterruptedException interrupted){
                    Thread.currentThread().interrupt();throw new InterruptedIOException();
                }
            }
        }
    }
    private long downloadOnce(String session,String hash,int index,JSONObject row,File dst,File part,Bytes progress) throws Exception {
        valid(hash.matches(HASH)&&index>=0&&index<6000);
        valid(part.equals(part.getCanonicalFile())&&(!part.exists()||part.isFile())&&!dst.exists());
        long size=row.getLong("size"),offset=part.length();
        if(part.exists()&&offset>=size){
            if(offset==size)try(InputStream in=new FileInputStream(part)){
                if(copy(in,row,null)){valid(part.renameTo(dst));return 0;}
            }
            valid(part.delete());offset=0;
        }
        HttpURLConnection c=connect("file/"+hash+"/"+index,session,null,offset);
        try(InputStream in=c.getInputStream()){
            if(c.getResponseCode()==206){
                require(("bytes "+offset+"-"+(size-1)+"/"+size).equals(c.getHeaderField("Content-Range")),
                        "断点不匹配，请重新检查版本。");
            }else offset=0;
            valid(c.getContentLengthLong()==size-offset);
            byte[] buf=new byte[BUFFER];
            long count=offset,last=0;
            try(FileOutputStream out=new FileOutputStream(part,offset>0)){
                for(int n;(n=in.read(buf))!=-1;){
                    running();count+=n;valid(count<=size);
                    out.write(buf,0,n);
                    long now=System.nanoTime();
                    if(now-last>200_000_000L){progress.update(count-offset);last=now;}
                }
                out.getFD().sync();
            }
            if(count!=size)throw new EOFException();
            try(InputStream check=new FileInputStream(part)){
                if(!copy(check,row,null)){
                    part.delete();
                    throw new Invalid("文件校验未通过，保留原副本。");
                }
            }
            valid(!dst.exists()&&part.renameTo(dst));
            return size-offset;
        }finally{c.disconnect();}
    }
    static boolean copy(InputStream in,JSONObject row,File dst) throws Exception {
        long expected=row.getLong("size"),count=0;
        MessageDigest sha=MessageDigest.getInstance("SHA-256");
        byte[] buffer=new byte[BUFFER];
        if(dst!=null)valid(dst.createNewFile());
        try(FileOutputStream out=dst==null?null:new FileOutputStream(dst)){
            for(int n;(n=in.read(buffer))!=-1;){
                running();
                count+=n;
                if(count>expected)return false;
                sha.update(buffer,0,n);
                if(out!=null)out.write(buffer,0,n);
            }
            if(out!=null)out.getFD().sync();
        }
        return count==expected&&hex(sha.digest()).equals(row.getString("sha256"));
    }
    static long integer(JSONObject item,String key,long low,long high) throws Exception {
        Object o=item.get(key);
        valid(o instanceof Integer||o instanceof Long);
        long n=((Number)o).longValue();
        valid(n>=low&&n<=high);
        return n;
    }
    static String text(JSONObject item,String key,int limit) throws Exception {
        Object o=item.get(key);
        valid(o instanceof String);
        String s=(String)o;
        valid(s.codePointCount(0,s.length())<=limit);
        return s;
    }
    static String ext(String path){
        int dot=path.lastIndexOf('.');
        return dot<0?"":path.substring(dot+1).toLowerCase(Locale.ROOT);
    }
    static boolean webPath(String name){
        return WEB.contains(" "+ext(name)+" ")&&ext(name).matches("[a-z0-9]+");
    }
    static String safe(String path) throws Exception {
        valid(!path.isEmpty()&&path.length()<=1536);
        String normalized=Normalizer.normalize(path,Normalizer.Form.NFKC).toLowerCase(Locale.ROOT);
        String[] parts=normalized.split("/",-1);
        valid(parts.length<=33&&!BAD.matcher(normalized).find()&&parts.length==path.split("/",-1).length);
        for(String p:parts)valid(!p.isEmpty()&&!p.startsWith(".")&&!p.endsWith(".")&&p.trim().equals(p)
                &&p.getBytes(StandardCharsets.UTF_8).length<=320&&!RESERVED.matcher(p).matches());
        return normalized;
    }
    static JSONObject verify(JSONObject pkg,String work,String pin,String expected) throws Exception {
        String key=pkg.getString("key");
        require(pin.isEmpty()||pin.equals(key),"发布者签名已更换，拒绝覆盖。");
        byte[] raw=decode(pkg.getString("payload"),MAX/2);
        require(expected.equals(hash(raw)),"分享清单摘要不匹配。");
        PublicKey publicKey=KeyFactory.getInstance("EC").generatePublic(new X509EncodedKeySpec(decode(key,256)));
        valid(publicKey instanceof ECPublicKey&&((ECPublicKey)publicKey).getParams().getCurve().getField().getFieldSize()==256);
        Signature verifier=Signature.getInstance("SHA256withECDSA");
        verifier.initVerify(publicKey);verifier.update(raw);
        require(verifier.verify(decode(pkg.getString("signature"),128)),"无法验证发布者签名。");
        JSONObject info=new JSONObject(new String(raw,StandardCharsets.UTF_8));
        valid("qitai-share-v1".equals(info.getString("app"))&&work.equals(info.getString("work")));
        integer(info,"revision",1,10000000);
        integer(info,"created",1,4102444800L);
        valid(!text(info,"title",80).trim().isEmpty()&&!text(info,"author",80).trim().isEmpty());
        text(info,"description",800);text(info,"license",120);text(info,"note",600);
        String kind=info.getString("kind"),entry=info.getString("entry");
        boolean web=kind.equals("web"),found=false;
        valid((web||kind.equals("files"))&&info.get("spa") instanceof Boolean);
        if(web)valid(!entry.contains("/")&&(ext(entry).equals("html")||ext(entry).equals("htm")));
        else valid(entry.isEmpty()&&!info.getBoolean("spa"));
        JSONArray files=info.getJSONArray("files");
        valid(files.length()>0&&files.length()<=6000);
        Set<String> names=new HashSet<>(),dirs=new HashSet<>();
        Map<String,Long> lengths=new HashMap<>();
        long sum=0;
        for(int i=0;i<files.length();i++){
            JSONObject row=files.getJSONObject(i);
            String path=text(row,"path",768),name=safe(path);
            valid(names.add(name)&&!dirs.contains(name));
            for(int p=name.indexOf('/');p>=0;p=name.indexOf('/',p+1)){
                String folder=name.substring(0,p);
                valid(!names.contains(folder));dirs.add(folder);
            }
            if(path.equals(entry))found=true;
            if(web)valid(WEB.contains(" "+ext(path)+" ")&&ext(path).matches("[a-z0-9]+"));
            String sha=text(row,"sha256",64);valid(sha.matches(HASH));
            long size=integer(row,"size",0,1073741824L);
            valid(!lengths.containsKey(sha)||lengths.get(sha)==size);
            lengths.put(sha,size);
            sum+=size;
            valid(sum<=4294967296L);
        }
        valid(!web||found);
        return info;
    }
    static JSONObject summary(JSONObject info) throws Exception {
        JSONObject item=new JSONObject();
        for(String key:META)item.put(key,info.get(key));
        JSONArray rows=info.getJSONArray("files");
        long size=0;
        for(int i=0;i<rows.length();i++)size+=rows.getJSONObject(i).getLong("size");
        return item.put("count",rows.length()).put("size",size);
    }
}

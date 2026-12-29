package cn.qitai.hub;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.spec.ECGenParameterSpec;
import java.util.*;
import java.util.regex.Pattern;
import org.json.*;
import static cn.qitai.hub.ShareProtocol.*;

/** A fresh, ephemeral publisher. No pairing, update, or source publisher credentials. */
final class DirectOffer implements Closeable {
    static final SecureRandom RANDOM=new SecureRandom();
    static String random(int n){
        byte[] b=new byte[n];RANDOM.nextBytes(b);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(b);
    }
    static String work(){
        byte[] b=new byte[12];RANDOM.nextBytes(b);return hex(b);
    }
    private static final Pattern PRIVATE=Pattern.compile(
        "(^|[-_. ])(private|passwd|passwords?|credentials?|secrets?|tokens?|keys?|keystore|wallet|cookies?|settings|"+
        "accounts?|env|database|id_rsa|id_ed25519|id_ecdsa|id_dsa|service[-_]?account|apikey|api[-_]key|config|"+
        "auth|profiles|local\\.properties)([-_. ]|$)|\\.(pem|key|pfx|p12|jks|kdbx|sqlite3?|db3?|qitai|der|keystore|log|bak|tmp|lnk|url|reg|rdp|ppk)$|-(wal|shm|journal)$");
    private static final Set<String> BLOCKED=new HashSet<>(Arrays.asList(
        "node_modules","__pycache__","venv","logs","log","backups","backup","ssh","appdata",
        "system volume information","$recycle.bin","library.json","visitors.json","qitai.json","desktop.ini",
        "thumbs.db","ntuser.dat","publisher.json","received.json","__launch","__grant","__qitai_enter",
        "__qitai_progress","__qitai_sync.js","_qitai"));
    static boolean allowed(String path){
        try{
            if(path.codePointCount(0,path.length())>768)return false;
            for(String s:safe(path).split("/"))
                if(s.getBytes(StandardCharsets.UTF_8).length>240||s.codePointCount(0,s.length())>200||
                        BLOCKED.contains(s)||PRIVATE.matcher(s).find())return false;
            return true;
        }catch(Exception invalid){return false;}
    }
    static KeyPair identity() throws Exception {
        KeyPairGenerator gen=KeyPairGenerator.getInstance("EC");
        gen.initialize(new ECGenParameterSpec("secp256r1"));return gen.generateKeyPair();
    }
    // v1 canonical UTF-8. Keys are fixed ASCII, no escaped forward slashes.
    private static String canonical(Object value) throws Exception {
        if(value instanceof String){
            StringBuilder s=new StringBuilder("\"");
            for(char c:((String)value).toCharArray()){
                valid(c>=32&&Character.getType(c)!=Character.FORMAT&&!Character.isISOControl(c));
                if(c=='"'||c=='\\')s.append('\\');
                s.append(c);
            }
            return s.append('"').toString();
        }
        if(value instanceof JSONObject){
            JSONObject o=(JSONObject)value;
            TreeSet<String> keys=new TreeSet<>();
            for(Iterator<String> it=o.keys();it.hasNext();)keys.add(it.next());
            StringJoiner parts=new StringJoiner(",","{","}");
            for(String k:keys)parts.add(canonical(k)+":"+canonical(o.get(k)));
            return parts.toString();
        }
        if(value instanceof JSONArray){
            JSONArray a=(JSONArray)value;
            StringJoiner parts=new StringJoiner(",","[","]");
            for(int i=0;i<a.length();i++)parts.add(canonical(a.get(i)));
            return parts.toString();
        }
        valid(value instanceof Integer||value instanceof Long||value instanceof Boolean);
        return value.toString();
    }

    final File folder;
    final JSONArray rows=new JSONArray();
    final Set<String> names=new HashSet<>();
    long total;
    String title="文件分享",entry="",hash;
    int skipped,revision,unsupported;
    boolean projectOnly;
    final List<String> pages=new ArrayList<>();
    boolean spa,web=true;
    JSONObject pkg;
    DirectOffer(File cache) throws Exception {
        folder=new File(cache,"send-"+work());
        require(folder.mkdir(),"空间不足，无法准备分享。");
    }
    interface Source { InputStream open() throws Exception; }
    void add(String path,String expected,Source source) throws Exception {
        running();
        if(!allowed(path)){skipped++;return;}
        if(projectOnly&&!webPath(path)){unsupported++;return;}
        require(rows.length()<6000,"一次最多 6000 个文件。");
        require(names.add(safe(path)),"文件名冲突，请调整选择范围。");
        File out=new File(folder,Integer.toString(rows.length()));
        MessageDigest sha=MessageDigest.getInstance("SHA-256");
        long size=0;
        try(InputStream in=source.open();FileOutputStream stream=new FileOutputStream(out)){
            require(in!=null,"无法读取所选文件。");
            byte[] buf=new byte[BUFFER];
            for(int n;(n=in.read(buf))!=-1;){
                running();size+=n;total+=n;
                require(size<=1073741824L&&total<=4294967296L,"单文件最多 1 GiB，总计最多 4 GiB。");
                if(size%4194304<n)require(folder.getUsableSpace()>16777216L,"手机存储空间不足。");
                sha.update(buf,0,n);stream.write(buf,0,n);
            }
        }
        String sum=hex(sha.digest());
        require(expected==null||expected.equals(sum),"本机副本校验失败，已停止准备。");
        rows.put(new JSONObject().put("path",path).put("size",size).put("sha256",sum));
        if(!webPath(path))web=false;
        if(!path.contains("/")&&(ext(path).equals("html")||ext(path).equals("htm")))pages.add(path);
    }
    void finishSelection(String previous) throws Exception {
        if(!projectOnly){web=false;entry="";return;}
        require(web&&!pages.isEmpty(),"请选含有网页首页的目录，或单独选择一个 HTML / HTM 文件。");
        pages.sort(String.CASE_INSENSITIVE_ORDER);
        if(!previous.isEmpty())entry=previous;
        if(!entry.isEmpty()){
            require(pages.contains(entry),"找不到原来的网页首页，请核对项目范围。");
            return;
        }
        for(String home:new String[]{"index.html","index.htm"}){
            for(String page:pages)if(page.equalsIgnoreCase(home)){entry=page;return;}
        }
        if(pages.size()==1)entry=pages.get(0);
    }
    boolean asWeb(){return web&&!entry.isEmpty();}
    void sign(KeyPair key,String work,int rev,String name,boolean project) throws Exception {
        require(rows.length()>0,"没有可发送的文件。已排除隐藏项、配置、密钥及不兼容的路径。");
        require(!project||asWeb(),"项目不完整，请改用文件形式分享。");
        title=name.trim();revision=rev;
        JSONObject info=new JSONObject().put("app","qitai-share-v1").put("work",work)
            .put("author","栖台 · 安卓直传").put("description","").put("license","").put("note","")
            .put("title",title).put("revision",rev).put("created",System.currentTimeMillis()/1000)
            .put("kind",project?"web":"files").put("entry",project?entry:"").put("spa",project&&spa).put("files",rows);
        byte[] raw=canonical(info).getBytes(StandardCharsets.UTF_8);
        require(raw.length<=MAX/2,"清单过大，请减少文件或缩短路径。");
        Signature signer=Signature.getInstance("SHA256withECDSA");signer.initSign(key.getPrivate());signer.update(raw);
        Base64.Encoder enc=Base64.getEncoder();
        hash=hash(raw);
        pkg=new JSONObject().put("key",enc.encodeToString(key.getPublic().getEncoded()))
            .put("payload",enc.encodeToString(raw)).put("signature",enc.encodeToString(signer.sign()));
        verify(pkg,work,"",hash);
    }
    static void cleanup(File base){
        File[] dirs=base.listFiles(f->f.getName().matches("send-[a-f0-9]{24}")&&
                f.lastModified()<System.currentTimeMillis()-86400000L);
        if(dirs!=null)for(File dir:dirs){
            try{
                if(!dir.equals(dir.getCanonicalFile()))continue;
                File[] files=dir.listFiles(f->f.getName().matches("[0-9]{1,4}"));
                if(files!=null)for(File f:files)if(f.equals(f.getCanonicalFile()))f.delete();
                dir.delete();
            }catch(IOException ignored){}
        }
    }
    @Override public void close(){
        File[] files=folder.listFiles();
        if(files!=null)for(File file:files)file.delete();
        folder.delete();
    }
}

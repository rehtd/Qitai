package cn.qitai.hub;

import org.json.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import static cn.qitai.hub.ShareProtocol.*;

/** Independent recipient library. Call on WORKER; only explicitly confirmed versions become current. */
final class ShareStore {
    static final ExecutorService WORKER=Executors.newSingleThreadExecutor();
    // The UI opens a fresh store for every task on WORKER. Retain only a short-lived
    // unconfirmed visit in memory, so inspecting the same link twice uses one slot.
    private static final Map<String,Visit> visits=new LinkedHashMap<>();
    private static final class Visit {
        final String session;
        final long created=System.nanoTime();
        Visit(String session){this.session=session;}
    }
    private final File root,index;
    private final JSONObject shelf;
    static long now(){return System.currentTimeMillis()/1000;}
    interface Progress {
        void update(int done,int total,long bytes);
        default void retry(int index,int attempt,String reason) {}
    }
    interface Reminder {boolean notify(String id,int version);}

    ShareStore(File folder) throws Exception {
        root=new File(folder,"received-v1").getCanonicalFile();
        require(root.isDirectory()||root.mkdirs(),"无法打开本机接收目录。");
        index=new File(root,"shelf.json");
        shelf=index.exists()?readJson(index):new JSONObject();
        File[] expired=root.listFiles(f->f.getName().matches("resume-[a-f0-9]{64}")&&f.lastModified()<System.currentTimeMillis()-86400000L);
        if(expired!=null)for(File path:expired)clean(path);
        // A process killed before the final rename leaves only a private, unfinished staging directory.
        File[] stale=root.listFiles(f->f.getName().matches("incoming-[a-f0-9]{32}"));
        if(stale!=null)for(File path:stale)clean(path);
    }
    static JSONObject readJson(File path) throws Exception {
        valid(path.isFile()&&path.equals(path.getCanonicalFile()));
        try(InputStream in=new FileInputStream(path)){
            return new JSONObject(new String(read(in,MAX),StandardCharsets.UTF_8));
        }
    }
    static void atomic(File file,JSONObject json) throws Exception {
        byte[] bytes=json.toString().getBytes(StandardCharsets.UTF_8);
        require(bytes.length<=MAX,"本机版本记录已满，请先整理。");
        File tmp=File.createTempFile("new",".part",file.getParentFile());
        try{
            try(FileOutputStream out=new FileOutputStream(tmp)){
                out.write(bytes);out.getFD().sync();
            }
            Files.move(tmp.toPath(),file.toPath(),StandardCopyOption.ATOMIC_MOVE,StandardCopyOption.REPLACE_EXISTING);
        }finally{tmp.delete();}
    }
    private void persist() throws Exception {atomic(index,shelf);}
    JSONObject get(String id) throws Exception {
        require(id!=null&&id.matches("[a-f0-9]{16}")&&shelf.has(id),"找不到分享记录。");
        return shelf.getJSONObject(id);
    }
    List<JSONObject> items() throws Exception {
        List<JSONObject> out=new ArrayList<>();
        for(Iterator<String> it=shelf.keys();it.hasNext();)out.add(get(it.next()));
        Collections.sort(out,(a,b)->{
            int order=Long.compare(b.optLong("updated"),a.optLong("updated"));
            return order!=0?order:a.optString("id").compareTo(b.optString("id"));
        });
        return out;
    }
    // Minimal display model. Never inject a station URL, session or link into the manager.
    JSONArray library() throws Exception {
        JSONArray out=new JSONArray();
        for(JSONObject rec:items()){
            JSONObject latest=rec.getJSONObject("latest");
            String copy=rec.optString("current","");
            if(!"web".equals(latest.optString("kind"))||!copy.matches("[0-9a-f]{32}"))continue;
            JSONObject saved=rec.getJSONObject("copies").optJSONObject(copy);
            if(saved==null)continue;
            int revision=saved.getInt("revision");
            out.put(new JSONObject().put("id",rec.getString("id")).put("copy",copy)
                    .put("title",saved.optString("title",latest.getString("title")))
                    .put("author",saved.optString("author",latest.getString("author")))
                    .put("revision",revision).put("size",saved.getLong("size"))
                    .put("newer",revision<latest.getInt("revision")));
        }
        return out;
    }
    boolean subscriptions() throws Exception {
        for(JSONObject rec:items())if(rec.optBoolean("subscribed"))return true;
        return false;
    }
    private File folder(String id,String copy) throws Exception {
        valid(id.matches("[a-f0-9]{16}")&&copy.matches("[a-f0-9]{32}"));
        File path=new File(root,id+"-"+copy);
        valid(path.equals(path.getCanonicalFile()));
        return path;
    }
    static File file(File dir,JSONObject row) throws Exception {
        String sha=row.getString("sha256");
        valid(sha.matches(HASH));
        File f=new File(dir,sha);
        valid(f.equals(f.getCanonicalFile()));
        return f;
    }
    private static boolean same(File dir,JSONObject row) throws Exception {
        File f=file(dir,row);
        if(!f.isFile()||f.length()!=row.getLong("size"))return false;
        try(InputStream in=new FileInputStream(f)){return copy(in,row,null);}
    }
    // Only touches flat, app-owned version directories, never an exported user file.
    private static void clean(File dir) throws Exception {
        if(!dir.equals(dir.getCanonicalFile())||!dir.isDirectory())return;
        File[] files=dir.listFiles();
        if(files!=null)for(File f:files)if(f.isFile()&&f.equals(f.getCanonicalFile()))f.delete();
        dir.delete();
    }
    static final class Saved {
        final File directory;
        final JSONObject manifest;
        final List<String> changed=new ArrayList<>();
        // Saving, update comparisons and exports always verify all bytes. On a
        // fresh HTML launch, verify large media at its first request so that
        // opening one lesson does not require reading an entire course again.
        private final Set<String> pendingMedia=new HashSet<>();
        Saved(File dir,JSONObject data) throws Exception {this(dir,data,false);}
        Saved(File dir,JSONObject data,boolean onDemand) throws Exception {
            directory=dir;manifest=data;
            JSONArray rows=manifest.getJSONArray("files");
            Set<String> known=new HashSet<>();
            for(int i=0;i<rows.length();i++){
                JSONObject row=rows.getJSONObject(i);
                String sha=row.getString("sha256");
                if(!known.add(sha))continue;
                String path=row.getString("path");
                if(onDemand&&row.getLong("size")>=1048576&&
                        ext(path).matches("mp3|ogg|oga|wav|m4a|aac|flac|opus|mp4|webm|m4v|mov|ogv|m4s")){
                    File media=file(dir,row);
                    if(media.isFile()&&media.length()==row.getLong("size"))pendingMedia.add(sha);
                    else changed.add(path);
                }else if(!same(dir,row))changed.add(path);
            }
        }
        synchronized File checkedFile(JSONObject row) throws Exception {
            String sha=row.getString("sha256");
            if(pendingMedia.contains(sha)){
                valid(same(directory,row));
                pendingMedia.remove(sha);
            }
            return file(directory,row);
        }
        boolean dirty(){return !changed.isEmpty();}
    }
    Saved saved(String id,String selected) throws Exception {return saved(id,selected,false);}
    Saved saved(String id,String selected,boolean playback) throws Exception {
        JSONObject rec=get(id);
        if(selected.isEmpty())selected=rec.optString("current","");
        if(selected.isEmpty())return null;
        JSONObject version=rec.getJSONObject("copies").getJSONObject(selected);
        File dir=folder(id,selected);
        JSONObject pkg=readJson(new File(dir,"manifest.json"));
        return new Saved(dir,verify(pkg,rec.getString("work"),rec.getString("key"),version.getString("hash")),playback);
    }
    static final class Preview {
        final JSONObject record,manifest;
        final String baseline;
        Preview(JSONObject r,JSONObject m,JSONObject old) throws Exception {
            record=r;manifest=m;baseline=priorState(old);
        }
        private static String priorState(JSONObject old) throws Exception {
            if(old==null)return "";
            return digest(new JSONArray().put(old.optString("link")).put(old.optString("current"))
                    .put(old.optString("remark")).put(old.optBoolean("subscribed")).put(old.optBoolean("stopped"))
                    .put(old.getString("hash")).put(old.getJSONObject("copies").length()).toString());
        }
    }
    private static void apply(JSONObject r,JSONObject data) throws Exception {
        JSONObject info=data.getJSONObject("info"),old=r.optJSONObject("latest");
        if(old!=null){
            int rev=info.getInt("revision"),prev=old.getInt("revision");
            require(old.getString("kind").equals(info.getString("kind"))&&
                (rev>prev||rev==prev&&r.getString("hash").equals(data.getString("hash"))),"版本过旧或内容冲突，无法更新。");
            if(rev>prev)require(r.getJSONObject("policy").optBoolean("follow"),"固定链接的内容发生变化，已拒绝更新。");
        }
        JSONObject policy=data.getJSONObject("policy"),clean=new JSONObject();
        for(String key:new String[]{"download","password","follow","expires","slots"})clean.put(key,policy.get(key));
        r.put("latest",summary(info)).put("policy",clean).put("hash",data.getString("hash"))
                .put("error","").put("checked",now()).put("stopped",false);
    }
    private String visitKey(String link) throws Exception {
        return digest(root.getPath()+"\n"+link);
    }
    Preview inspect(String link,String password) throws Exception {
        ShareProtocol net=new ShareProtocol(link);
        JSONObject old=shelf.optJSONObject(net.id);
        String prior=old!=null&&link.equals(old.optString("link"))?old.optString("session",""):"";
        String key=visitKey(link);
        long now=System.nanoTime();
        visits.values().removeIf(v->now-v.created>=1800_000_000_000L);
        if(prior.isEmpty()&&visits.containsKey(key))prior=visits.get(key).session;
        String session=net.enter(password,prior);
        if(old==null||!link.equals(old.optString("link"))){
            if(visits.size()>=8&&!visits.containsKey(key))visits.remove(visits.keySet().iterator().next());
            visits.put(key,new Visit(session));
        }
        JSONObject result=net.fetch(session,old==null?"":old.getString("key"),"",0);
        require(old!=null||shelf.length()<200,"本机已收藏 200 个链接，请先整理。");
        JSONObject r=old==null?new JSONObject().put("copies",new JSONObject()).put("current",""):
                new JSONObject(old.toString());
        r.put("id",net.id).put("work",net.work).put("base",net.base).put("link",link)
                .put("key",result.getJSONObject("package").getString("key")).put("session",session);
        apply(r,result);
        return new Preview(r,result.getJSONObject("info"),old);
    }
    private JSONObject prepare(Preview preview,boolean subscribe,String remark) throws Exception {
        JSONObject r=new JSONObject(preview.record.toString());
        String id=r.getString("id");
        JSONObject old=shelf.optJSONObject(id);
        require(preview.baseline.equals(Preview.priorState(old)),"本机记录有变化，请重新验证链接。");
        require(old!=null||shelf.length()<200,"本机已收藏 200 个链接，请先整理。");
        if(old!=null){
            require(r.getString("key").equals(old.getString("key"))&&
                    old.getJSONObject("latest").getInt("revision")<=r.getJSONObject("latest").getInt("revision"),
                    "已有更新的记录，请重新打开链接。");
            r.put("copies",old.getJSONObject("copies")).put("current",old.getString("current"));
        }
        r.put("subscribed",subscribe&&r.getJSONObject("policy").getBoolean("follow"))
                .put("notified",r.getJSONObject("latest").getInt("revision")).put("updated",now()).put("remark",remark);
        return r;
    }
    JSONObject remember(Preview preview,boolean subscribe,String remark) throws Exception {
        JSONObject r=prepare(preview,subscribe,remark);
        shelf.put(r.getString("id"),r);
        persist();
        visits.remove(visitKey(r.getString("link")));
        return r;
    }
    // The first download records neither a bookmark nor a subscription on failure.
    JSONObject importCopy(Preview preview,boolean subscribe,String remark,Progress progress) throws Exception {
        JSONObject rec=prepare(preview,subscribe,remark);
        require(rec.getJSONObject("copies").length()==0,"已有本机版本，请打开详情核对更新。");
        require(rec.getJSONObject("policy").getBoolean("download"),"未授权保存副本。");
        ShareProtocol net=new ShareProtocol(rec.getString("link"));
        JSONObject data=net.fetch(rec.getString("session"),rec.getString("key"),"",0);
        String hash=rec.getString("hash");
        require(hash.equals(data.getString("hash"))&&net.checkedDownload&&
                data.getJSONObject("policy").getBoolean("follow")==rec.getJSONObject("policy").getBoolean("follow"),
                "版本或权限已变化，请重新验证。");
        apply(rec,data);
        JSONObject result=storeVersion(net.id,new Plan(rec,data,null),hash,false,progress);
        visits.remove(visitKey(rec.getString("link")));
        return result;
    }
    JSONObject edit(String id,String remark,boolean subscribe) throws Exception {
        JSONObject r=get(id);
        if(subscribe)require(!r.optBoolean("stopped")&&r.getJSONObject("policy").optBoolean("follow"),"链接不可订阅。");
        if(subscribe!=r.optBoolean("subscribed"))r.put("notified",r.getJSONObject("latest").getInt("revision"));
        r.put("remark",remark).put("subscribed",subscribe);
        persist();return r;
    }
    JSONObject forget(String id) throws Exception {
        JSONObject r=get(id);
        if(r.has("link"))visits.remove(visitKey(r.getString("link")));
        if(r.getJSONObject("copies").length()==0){shelf.remove(id);persist();return null;}
        r.remove("link");r.remove("session");
        r.put("subscribed",false).put("stopped",true).put("error","已移除在线链接，保留离线版本。");
        persist();return r;
    }
    JSONObject check(String id,boolean full,Reminder reminder) throws Exception {
        JSONObject rec=get(id);
        require(!rec.optBoolean("stopped"),"链接失效，请重新接收。");
        ShareProtocol net=new ShareProtocol(rec.getString("link"));
        valid(net.id.equals(id));
        JSONObject data;
        try{
            data=net.fetch(rec.getString("session"),rec.getString("key"),full?"":rec.getString("hash"),
                    full?0:rec.getJSONObject("latest").getInt("revision"));
            if(data!=null)apply(rec,data);
            else rec.getJSONObject("policy").put("expires",net.checkedExpiry);
            rec.put("checked",now()).put("error","");
        }catch(Gone gone){
            rec.put("stopped",true).put("subscribed",false).put("error",gone.getMessage());persist();throw gone;
        }catch(Exception e){
            rec.put("error","暂时无法检查来源，原有内容未改变。");persist();throw e;
        }
        int rev=rec.getJSONObject("latest").getInt("revision");
        if(reminder!=null&&rec.optBoolean("subscribed")&&rev>rec.optInt("notified",0)&&reminder.notify(id,rev))
            rec.put("notified",rev);
        persist();
        return data;
    }
    static final class Plan {
        final JSONObject rec,remote;
        final Saved old;
        final List<String> added=new ArrayList<>(),removed=new ArrayList<>(),changed=new ArrayList<>();
        final Set<String> available=new HashSet<>();
        long bytes;
        Plan(JSONObject record,JSONObject data,Saved prior) throws Exception {
            rec=record;remote=data;old=prior;
            Map<String,String> paths=new LinkedHashMap<>();
            if(old!=null){
                JSONArray before=old.manifest.getJSONArray("files");
                for(int i=0;i<before.length();i++){
                    JSONObject f=before.getJSONObject(i);
                    paths.put(f.getString("path"),f.getString("sha256"));
                    if(!old.dirty())available.add(f.getString("sha256"));
                }
            }
            JSONArray after=data.getJSONObject("info").getJSONArray("files");
            Set<String> known=new HashSet<>(available);
            for(int i=0;i<after.length();i++){
                JSONObject f=after.getJSONObject(i);
                String name=f.getString("path"),hash=f.getString("sha256"),last=paths.remove(name);
                if(last==null)added.add(name);
                else if(!last.equals(hash))changed.add(name);
                if(known.add(hash))bytes+=f.getLong("size");
            }
            removed.addAll(paths.keySet());
        }
        boolean dirty(){return old!=null&&old.dirty();}
        boolean sameVersion(){return old!=null&&!dirty()&&old.manifest.optInt("revision")==remote.optInt("revision");}
    }
    Plan diff(String id) throws Exception {
        JSONObject data=check(id,true,null);
        require(data.getJSONObject("policy").getBoolean("download"),"未授权保存副本。");
        return new Plan(get(id),data,saved(id,""));
    }
    JSONObject save(String id,String expected,boolean separate,Progress progress) throws Exception {
        return storeVersion(id,diff(id),expected,separate,progress);
    }
    private JSONObject storeVersion(String id,Plan plan,String expected,boolean separate,Progress progress) throws Exception {
        JSONObject rec=new JSONObject(plan.rec.toString()),data=plan.remote,info=data.getJSONObject("info");
        require(data.getString("hash").equals(expected),"作者已发布新版本，请重新检查。");
        require(!plan.dirty()||separate,"本机副本有变化，请确认另存。");
        if(plan.sameVersion())return rec;
        JSONObject copies=rec.getJSONObject("copies");
        require(copies.length()<100,"本机版本已满，请先整理旧版本。");
        String token=UUID.randomUUID().toString().replace("-","");
        File targetDirectory=folder(id,token),dst=new File(root,"incoming-"+token);
        JSONArray rows=info.getJSONArray("files");
        File partial=new File(root,"resume-"+digest(id+expected));
        valid(partial.equals(partial.getCanonicalFile())&&(partial.mkdir()||partial.isDirectory()));
        partial.setLastModified(System.currentTimeMillis());
        long required=0;
        Set<String> distinct=new HashSet<>();
        for(int i=0;i<rows.length();i++){
            JSONObject row=rows.getJSONObject(i);
            String sha=row.getString("sha256");
            if(!distinct.add(sha))continue;
            long size=row.getLong("size");
            File part=file(partial,row);
            long credit=part.isFile() && !plan.available.contains(sha) && part.length()<=size?part.length():0;
            required+=size-credit;
        }
        require(root.getUsableSpace()>required+16L*1024*1024&&dst.mkdir(),"没有足够的本机空间，已保留可续传部分。");
        boolean committed=false;
        Map<File,File> pending=new HashMap<>();
        try{
            long received=0;
            int count=0;
            ShareProtocol net=new ShareProtocol(rec.getString("link"));
            String session=rec.getString("session");
            Set<String> complete=new HashSet<>();
            for(int i=0;i<rows.length();i++){
                running();
                JSONObject row=rows.getJSONObject(i);
                String sha=row.getString("sha256");
                if(!complete.add(sha))continue;
                File target=file(dst,row);
                boolean reused=false;
                if(plan.available.contains(sha)){
                    try(InputStream in=new FileInputStream(file(plan.old.directory,row))){
                        reused=copy(in,row,target);
                    }
                    if(!reused)valid(target.delete());
                }
                if(!reused){
                    final long prior=received;
                    final int at=i;
                    File part=file(partial,row);
                    long amount=net.download(session,expected,i,row,target,part,new ShareProtocol.Bytes(){
                        public void update(long n){progress.update(at,rows.length(),prior+n);}
                        public void retry(int attempt,String reason){progress.retry(at,attempt,reason);}
                    });
                    // Keep a second name, never a second copy, until the version commits.
                    // A killed process can now resume completed files as well as the last partial.
                    try{Files.createLink(part.toPath(),target.toPath());}
                    catch(IOException|UnsupportedOperationException denied){pending.put(target,part);}
                    if(amount>0||row.getLong("size")==0)count++;
                    received+=amount;
                }
                if(i%8==0||i+1==rows.length())progress.update(i+1,rows.length(),received);
            }
            int revision=info.getInt("revision");
            require(net.fetch(session,rec.getString("key"),expected,revision)==null&&net.checkedDownload,"保存期间内容或权限已变更，请重新确认。");
            running();
            atomic(new File(dst,"manifest.json"),data.getJSONObject("package"));
            require(!new Saved(dst,info).dirty(),"副本校验失败，旧版未改动。");
            running();
            require(!targetDirectory.exists()&&dst.renameTo(targetDirectory),"无法提交本机副本，原版本未改变。");
            dst=targetDirectory;
            copies.put(token,new JSONObject().put("revision",revision).put("created",now()).put("hash",expected)
                    .put("title",info.getString("title")).put("author",info.getString("author"))
                    .put("size",rec.getJSONObject("latest").getLong("size")).put("downloads",count).put("bytes",received));
            rec.put("current",token).put("updated",now()).put("notified",revision);
            JSONObject before=shelf.optJSONObject(id);
            shelf.put(id,rec);
            try{persist();committed=true;}
            finally{if(!committed){if(before==null)shelf.remove(id);else shelf.put(id,before);}}
            return rec;
        }finally{
            if(!committed){
                for(Map.Entry<File,File> pair:pending.entrySet())
                    if(!pair.getValue().exists())pair.getKey().renameTo(pair.getValue());
                clean(dst);
            }else try{clean(partial);}catch(Exception ignored){}
        }
    }
    JSONObject restore(String id,String token) throws Exception {
        Saved version=saved(id,token);
        require(version!=null&&!version.dirty(),"所选版本无法完整校验，未切换。");
        JSONObject rec=get(id).put("current",token).put("updated",now());
        persist();return rec;
    }
    JSONObject removeCopy(String id,String token) throws Exception {
        JSONObject rec=get(id),all=rec.getJSONObject("copies");
        valid(all.has(token));
        File dir=folder(id,token);
        all.remove(token);
        if(token.equals(rec.getString("current")))rec.put("current","");
        persist();clean(dir);
        return rec;
    }
}

package cn.qitai.hub;

import java.io.*;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.util.*;
import org.json.JSONArray;
import org.json.JSONObject;

/** Each device credential has a separate private cache. No credential is stored in the snapshot. */
final class InboxStore {
    static final int FILE_LIMIT=32*1024*1024;
    private static final int BUDGET=96*1024*1024;
    private final File folder;

    InboxStore(File root,String key) throws Exception {
        if(key.isEmpty())throw new IOException();
        String name=hex(MessageDigest.getInstance("SHA-256").digest(key.getBytes(StandardCharsets.UTF_8)));
        folder=new File(root,"inbox-"+name);
        if(!folder.mkdirs() && !folder.isDirectory())throw new IOException();
    }

    static URI relay(String address) throws Exception {
        URI uri=new URI(address.trim());
        if(!"https".equalsIgnoreCase(uri.getScheme()) || uri.getHost()==null || uri.getUserInfo()!=null ||
                uri.getQuery()!=null || uri.getFragment()!=null || uri.getPort()==0 || uri.getPort()>65535 ||
                (!uri.getRawPath().isEmpty() && !uri.getRawPath().equals("/")))
            throw new IOException("请填写 HTTPS 根地址。");
        return new URI("https://"+uri.getRawAuthority());
    }

    static String hex(byte[] bytes){
        StringBuilder text=new StringBuilder();
        for(byte b:bytes)text.append(Integer.toHexString(256+(b&255)).substring(1));
        return text.toString();
    }

    private JSONObject read(String name) throws Exception {
        File file=new File(folder,name);
        if(!file.isFile())return new JSONObject();
        if(file.length()>10*1024*1024)throw new IOException();
        return new JSONObject(new String(Files.readAllBytes(file.toPath()),StandardCharsets.UTF_8));
    }

    private void save(String name,JSONObject data) throws Exception {
        File temp=new File(folder,name+".tmp");
        try(FileOutputStream out=new FileOutputStream(temp)){
            out.write(data.toString().getBytes(StandardCharsets.UTF_8));
            out.getFD().sync();
        }
        install(temp,new File(folder,name));
    }

    private static void install(File tmp,File target) throws IOException {
        Files.move(tmp.toPath(),target.toPath(),StandardCopyOption.ATOMIC_MOVE,StandardCopyOption.REPLACE_EXISTING);
    }

    // The overlay stays durable until the endpoint has acknowledged it AND a fresh list is installed.
    // Compare before removal so a second tap made during the request always survives.
    JSONObject pending() throws Exception {
        synchronized(InboxStore.class){return read("pending");}
    }

    void mark(String id,String field,String value) throws Exception {
        if(id==null || !id.matches("[a-f0-9]{32}") || field==null || value==null)throw new IOException();
        Object flag;
        if(field.equals("snoozeUntil") && value.matches("[0-9]{1,11}"))flag=Long.parseLong(value);
        else if(field.matches("read|saved|done|archived") && value.matches("0|1"))flag=value.equals("1");
        else throw new IOException();
        synchronized(InboxStore.class){
            JSONObject pending=pending();
            JSONObject item=pending.optJSONObject(id);
            if(item==null){
                if(pending.length()>=512)throw new IOException();
                item=new JSONObject().put("id",id);
            }
            if(field.equals("snoozeUntil") && (Long)flag>0)
                item.put("read",false).put("archived",false).put("done",false);
            else if(!field.equals("saved") && Boolean.TRUE.equals(flag) && item.has("snoozeUntil"))
                item.put("snoozeUntil",0);
            save("pending",pending.put(id,item.put(field,flag)));
        }
    }

    JSONObject snapshot() throws Exception {
        JSONObject result=read("snapshot");
        JSONObject pending=pending();
        JSONArray items=result.optJSONArray("items");
        if(items==null)items=new JSONArray();
        int unread=0;
        for(int i=0;i<items.length();i++){
            JSONObject item=items.getJSONObject(i);
            JSONObject change=pending.optJSONObject(item.getString("id"));
            if(change!=null)for(Iterator<String> it=change.keys();it.hasNext();){
                String key=it.next();
                item.put(key,change.get(key));
                if("snoozeUntil".equals(key))item.put("notifyAt",change.getLong(key));
            }
            if(!item.optBoolean("archived") && !item.optBoolean("read"))unread++;
        }
        return result.put("items",items).put("pending",pending.length()).put("unread",unread);
    }

    boolean refresh(JSONObject incoming,JSONObject sent,long seconds) throws Exception {
        JSONArray rows=incoming.getJSONArray("items");
        if(rows.length()>50)throw new IOException();
        for(int i=0;i<rows.length();i++){
            if(!rows.getJSONObject(i).getString("id").matches("[0-9a-f]{32}"))throw new IOException();
        }
        JSONObject old=read("snapshot");
        old.remove("synced");
        JSONObject fresh=new JSONObject().put("items",rows).put("settings",incoming.optJSONObject("settings"))
                .put("total",incoming.optInt("total",rows.length()));
        boolean changed=!fresh.toString().equals(old.toString());
        if(changed || sent.length()>0)save("snapshot",fresh.put("synced",seconds));
        synchronized(InboxStore.class){
            if(sent.length()>0){
                JSONObject left=pending();
                for(Iterator<String> it=sent.keys();it.hasNext();){
                    String id=it.next();
                    if(sent.get(id).toString().equals(left.optString(id)))left.remove(id);
                }
                save("pending",left);
            }
        }
        return changed || sent.length()>0;
    }

    static boolean quiet(JSONObject settings,int minute){
        if(settings==null || !settings.optBoolean("quiet"))return false;
        try {
            int start=minute(settings.getString("quietStart")),end=minute(settings.getString("quietEnd"));
            return start==end || (start<end ? minute>=start && minute<end : minute>=start || minute<end);
        }catch(Exception invalid){return true;}
    }

    private static int minute(String time) throws Exception {
        if(!time.matches("([01][0-9]|2[0-3]):[0-5][0-9]"))throw new IOException();
        return 60*Integer.parseInt(time.substring(0,2))+Integer.parseInt(time.substring(3));
    }

    interface Notify {void show(JSONObject item,boolean hide) throws Exception;}

    // Message timestamps are from the sender. Each mailbox can have its own clock.
    // Convert the local opt-in age to that clock, leaving quiet hours on the phone.
    void remindSynced(JSONObject snapshot,long enabled,long deviceTime,long serverTime,
                      int minute,Notify notifier) throws Exception {
        long now=serverTime>0 ? serverTime : deviceTime;
        long age=Math.max(0,deviceTime-enabled);
        remind(snapshot,Math.max(1,now-age-1),now,minute,notifier);
    }

    void remind(JSONObject snapshot,long since,long now,int minute,Notify notifier) throws Exception {
        JSONObject settings=snapshot.optJSONObject("settings");
        if(quiet(settings,minute))return;
        JSONObject previous=read("notified"),next=new JSONObject();
        JSONArray rows=snapshot.getJSONArray("items");
        int sent=0;
        for(int i=0;i<rows.length();i++){
            JSONObject item=rows.getJSONObject(i);
            String id=item.getString("id");
            long stamp=item.optLong("notifyAt",item.optLong("created"));
            long seen=previous.optLong(id);
            if(seen>0)next.put(id,seen);
            if(sent>=4 || stamp<since || stamp>now || seen>=stamp || !item.optBoolean("notify") ||
                    item.optBoolean("read") || item.optBoolean("archived") || item.optBoolean("done") ||
                    item.optLong("snoozeUntil")>now)continue;
            notifier.show(item,settings==null || settings.optBoolean("hidePreview",true));
            next.put(id,stamp);
            sent++;
        }
        if(!previous.toString().equals(next.toString()))save("notified",next);
    }

    static final class Attachment {
        final String id,hash,mime;
        final int size;
        final File file;
        Attachment(String message,JSONObject meta,File folder) throws Exception {
            id=message;
            hash=meta.getString("sha256");
            mime=meta.getString("mime");
            long n=meta.getLong("size");
            if(!hash.matches("[0-9a-f]{64}") || n<1 || n>FILE_LIMIT ||
                    !mime.matches("application/pdf|image/(png|jpeg|gif|webp|avif)|audio/(mpeg|mp4|aac|ogg|wav|webm|flac)|video/(mp4|webm|ogg|quicktime)"))
                throw new IOException();
            size=(int)n;
            file=new File(folder,hash);
        }
        boolean present(){return file.length()==size;}
        void write(InputStream input) throws Exception {
            File temp=new File(file.getParentFile(),"download.tmp");
            MessageDigest hashCheck=MessageDigest.getInstance("SHA-256");
            try {
                try(FileOutputStream output=new FileOutputStream(temp)){
                    byte[] buffer=new byte[32768];
                    int n,total=0;
                    while((n=input.read(buffer))!=-1){
                        if(n>size-total)throw new IOException();
                        output.write(buffer,0,n);
                        hashCheck.update(buffer,0,n);
                        total+=n;
                    }
                    if(total!=size || !hash.equals(hex(hashCheck.digest())))throw new IOException();
                }
                install(temp,file);
            }finally{temp.delete();}
        }
    }

    Map<String,Attachment> attachments(JSONObject payload) throws Exception {
        Map<String,Attachment> wanted=new LinkedHashMap<>();
        JSONArray rows=payload.getJSONArray("items");
        int bytes=0;
        for(int i=0;i<rows.length();i++){
            JSONObject row=rows.getJSONObject(i);
            JSONArray entries=row.optJSONArray("attachments");
            if(entries==null)continue;
            for(int j=0;j<entries.length() && wanted.size()<256;j++){
                JSONObject meta=entries.optJSONObject(j);
                if(meta==null || !meta.has("sha256"))continue;
                try{
                    Attachment file=new Attachment(row.getString("id"),meta,folder);
                    if(bytes+file.size<=BUDGET && !wanted.containsKey(file.hash)){
                        wanted.put(file.hash,file);
                        bytes+=file.size;
                    }
                }catch(Exception unsupported){/* May still be opened online. */}
            }
        }
        return wanted;
    }

    void prune(Map<String,Attachment> wanted) {
        File[] files=folder.listFiles();
        if(files==null)return;
        for(File file:files)if(file.getName().matches("[a-f0-9]{64}") &&
                !wanted.containsKey(file.getName()))file.delete();
    }

    Attachment find(String hash) throws Exception {
        if(hash==null || !hash.matches("[a-f0-9]{64}"))return null;
        JSONObject meta=read("media").optJSONObject(hash);
        if(meta==null)return null;
        Attachment file=new Attachment("",meta,folder);
        return file.present()?file:null;
    }

    void index(Map<String,Attachment> wanted) throws Exception {
        JSONObject index=new JSONObject();
        for(Attachment file:wanted.values())index.put(file.hash,new JSONObject()
                .put("sha256",file.hash).put("mime",file.mime).put("size",file.size));
        if(!index.toString().equals(read("media").toString()))save("media",index);
    }
}

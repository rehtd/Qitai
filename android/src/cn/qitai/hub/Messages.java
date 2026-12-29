package cn.qitai.hub;

import android.app.*;
import android.content.*;
import android.net.Uri;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.atomic.AtomicBoolean;
import org.json.*;

/** One foreground/background transport. No relay token ever enters the WebView. */
final class Messages {
    static final String CHANNEL="inbox";
    static final String ENABLED="notifyFrom", RELAY="relayUrl", SECRET="relayKey", CLICK="notificationKey";
    static final AtomicBoolean running=new AtomicBoolean();
    private final Context ctx;
    private final SharedPreferences prefs;
    private final String device,relay,secret;
    private volatile HubApi active;
    private volatile boolean cancelled;

    Messages(Context context) {
        ctx=context.getApplicationContext();
        prefs=HubApi.prefs(ctx);
        Map<String,?> values=prefs.getAll();
        device=value(values,"token");
        relay=value(values,RELAY);
        secret=value(values,SECRET);
    }

    private static String value(Map<String,?> values,String key){
        Object v=values.get(key);
        return v instanceof String?(String)v:"";
    }

    boolean current(){
        return !cancelled && !device.isEmpty() && device.equals(prefs.getString("token","")) &&
                relay.equals(prefs.getString(RELAY,"")) && secret.equals(prefs.getString(SECRET,""));
    }

    void stop(){
        cancelled=true;
        HubApi api=active;
        if(api!=null)new Thread(api::cancel,"qitai-stop-inbox").start();
    }

    static boolean permitted(Context ctx){
        NotificationManager manager=ctx.getSystemService(NotificationManager.class);
        NotificationChannel channel=manager.getNotificationChannel(CHANNEL);
        return manager.areNotificationsEnabled() && (channel==null || channel.getImportance()!=NotificationManager.IMPORTANCE_NONE);
    }

    private InboxStore box(boolean cloud) throws Exception {
        if(!current() || (cloud && (secret.isEmpty() || secret.equals(device))))throw new IOException();
        return new InboxStore(ctx.getFilesDir(),cloud ? device+"\n"+relay+"\n"+secret : device);
    }

    private JSONObject merged() throws Exception {
        JSONObject cache=box(false).snapshot();
        JSONArray items=cache.getJSONArray("items");
        for(int i=0;i<items.length();i++)items.getJSONObject(i).put("cloud",false);
        cache.put("notifications",prefs.contains(ENABLED) && permitted(ctx)).put("cloud",!relay.isEmpty());
        if(!relay.isEmpty()){
            JSONObject other=box(true).snapshot();
            JSONArray second=other.getJSONArray("items");
            Map<String,JSONObject> rows=new LinkedHashMap<>();
            for(int i=0;i<items.length();i++){
                JSONObject row=items.getJSONObject(i);
                rows.put(row.getString("id"),row);
            }
            for(int i=0;i<second.length();i++){
                JSONObject row=second.getJSONObject(i);
                String id=row.getString("id");
                JSONObject old=rows.get(id);
                if(old==null || old.optLong("updated")<row.optLong("updated"))rows.put(id,row.put("cloud",true));
            }
            List<JSONObject> ordered=new ArrayList<>(rows.values());
            ordered.sort((a,b)->Long.compare(b.optLong("created"),a.optLong("created")));
            int unread=0;
            for(JSONObject row:ordered)if(!row.optBoolean("read") && !row.optBoolean("archived"))unread++;
            cache.put("items",new JSONArray(ordered)).put("total",ordered.size()).put("unread",unread)
                    .put("pending",cache.optInt("pending")+other.optInt("pending"))
                    .put("synced",Math.max(cache.optLong("synced"),other.optLong("synced")));
        }
        return cache;
    }

    void mark(Uri uri) throws Exception {
        String id=uri.getQueryParameter("id");
        boolean cloud=false;
        if(!relay.isEmpty()){
            JSONArray items=merged().getJSONArray("items");
            for(int i=0;i<items.length();i++){
                JSONObject row=items.getJSONObject(i);
                if(row.getString("id").equals(id)){cloud=row.optBoolean("cloud");break;}
            }
        }
        box(cloud).mark(id,uri.getQueryParameter("field"),uri.getQueryParameter("value"));
        ctx.getSystemService(NotificationManager.class).cancel(id,1);
    }

    InboxStore.Attachment find(String hash) throws Exception {
        InboxStore.Attachment file=box(false).find(hash);
        return file==null && !relay.isEmpty()?box(true).find(hash):file;
    }

    WebResourceResponse response(String path,WebResourceRequest req) throws Exception {
        if(path.equals("/__inbox/cache")){
            byte[] data=merged().toString().getBytes(StandardCharsets.UTF_8);
            Map<String,String> headers=new HashMap<>();
            headers.put("Cache-Control","no-store");
            headers.put("X-Content-Type-Options","nosniff");
            return new WebResourceResponse("application/json","UTF-8",200,"OK",headers,new ByteArrayInputStream(data));
        }
        String prefix="/__inbox/file/";
        if(!path.startsWith(prefix))throw new IOException();
        InboxStore.Attachment file=find(path.substring(prefix.length()));
        if(file==null)return new WebResourceResponse("text/plain","UTF-8",404,"Not Found",
                Collections.emptyMap(),new ByteArrayInputStream(new byte[0]));
        String range=null;
        for(Map.Entry<String,String> entry:req.getRequestHeaders().entrySet())
            if("Range".equalsIgnoreCase(entry.getKey()))range=entry.getValue();
        OfflineStore.Response res=OfflineStore.streamResponse(file.file,file.mime,file.size,range);
        return new WebResourceResponse(res.mime,null,res.status,res.status==200?"OK":
                res.status==206?"Partial Content":"Range Not Satisfiable",res.headers,res.body);
    }

    void sync(Runnable changed){sync(changed,false);}

    void sync(Runnable changed,boolean background){
        if(!current() || !running.compareAndSet(false,true))return;
        try{
            if(!relay.isEmpty())pull(true,changed,false);
            if(current())pull(false,changed,background);
        }finally{active=null;running.set(false);}
    }

    // The inbox belongs to the pairing and survives route changes. The transport
    // must still match the currently verified origin before each new request.
    private HubApi transport(boolean cloud,boolean fresh) throws Exception {
        if(!current())throw new InterruptedIOException();
        if(cloud){
            if(active==null)active=HubApi.relay(relay,secret);
        }else if(active==null || fresh || !Routes.trusted(prefs,active.base)){
            active=Routes.resolve(prefs,fresh);
            if(!device.equals(active.token))throw new InterruptedIOException();
        }
        if(!current())throw new InterruptedIOException();
        return active;
    }

    private JSONObject snapshot(boolean cloud) throws Exception {
        try{
            return transport(cloud,false).inbox("sync",new JSONObject());
        }catch(HubApi.Unpaired revoked){
            throw revoked;
        }catch(IOException interrupted){
            // The route can fail between validation and the inbox read. Retry
            // just that read, never the preceding batch of user modifications.
            if(cloud || !current())throw interrupted;
            return transport(false,true).inbox("sync",new JSONObject());
        }
    }

    private void pull(boolean cloud,Runnable changed,boolean fresh){
        active=null;
        try {
            InboxStore store=box(cloud);
            transport(cloud,fresh);
            JSONObject pending=store.pending(),sent=new JSONObject();
            for(Iterator<String> keys=pending.keys();keys.hasNext() && sent.length()<32;){
                if(!current())return;
                String id=keys.next();
                JSONObject update=pending.getJSONObject(id);
                try {
                    transport(cloud,false).inbox("update",update);
                } catch(FileNotFoundException removed){/* Item deleted on server. */}
                sent.put(id,update);
            }
            JSONObject result=snapshot(cloud);
            if(!current())return;
            long now=System.currentTimeMillis()/1000;
            boolean updated=store.refresh(result,sent,now);
            if(updated)changed.run();
            long since=prefs.getLong(ENABLED,0);
            if(since>0 && permitted(ctx)){
                Calendar c=Calendar.getInstance();
                store.remindSynced(store.snapshot(),since,now,result.optLong("serverTime",now),
                        60*c.get(Calendar.HOUR_OF_DAY)+c.get(Calendar.MINUTE),this::notifyUser);
            }
            Map<String,InboxStore.Attachment> files=store.attachments(result);
            store.index(files);
            store.prune(files);
            int downloaded=0,failures=0;
            for(InboxStore.Attachment file:files.values()){
                if(!current() || failures>=3 || downloaded>=12)break;
                if(file.present())continue;
                try(InputStream in=transport(cloud,false).attachment(file.id,file.hash)){
                    file.write(in);
                    downloaded++;
                }catch(HubApi.Unpaired revoked){throw revoked;}
                catch(Exception unavailable){failures++;}
            }
            if(downloaded>0)changed.run();
        } catch(Exception offline){/* Keep the last valid snapshot and pending queue. */}
    }

    private void notifyUser(JSONObject row,boolean hide) throws Exception {
        String key=prefs.getString(CLICK,"");
        if(key.isEmpty() || !current() || !prefs.contains(ENABLED))throw new IOException();
        String id=row.getString("id");
        NotificationManager manager=ctx.getSystemService(NotificationManager.class);
        NotificationChannel channel=new NotificationChannel(CHANNEL,"项目消息",NotificationManager.IMPORTANCE_DEFAULT);
        channel.setLockscreenVisibility(Notification.VISIBILITY_PRIVATE);
        manager.createNotificationChannel(channel);
        Intent open=new Intent(ctx,MainActivity.class).setAction("inbox."+id)
                .putExtra(CLICK,key).addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP|Intent.FLAG_ACTIVITY_SINGLE_TOP);
        PendingIntent click=PendingIntent.getActivity(ctx,0,open,PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
        Notification notification=new Notification.Builder(ctx,CHANNEL)
                .setSmallIcon(android.R.drawable.ic_dialog_email)
                .setContentTitle(hide?"栖台有新消息":row.optString("title","栖台"))
                .setContentText(hide?"点按查看详情":row.optString("summary",row.optString("sourceName")))
                .setVisibility(Notification.VISIBILITY_PRIVATE).setAutoCancel(true).setContentIntent(click).build();
        manager.notify(id,1,notification);
    }

    static String messageId(Intent intent,SharedPreferences prefs) {
        if(intent==null || intent.getData()!=null)return "";
        String action=intent.getAction(),key=prefs.getString(CLICK,"");
        if(action==null || !action.matches("inbox\\.[a-f0-9]{32}") || key.isEmpty() ||
                !key.equals(intent.getStringExtra(CLICK)))return "";
        return action.substring(6);
    }
}

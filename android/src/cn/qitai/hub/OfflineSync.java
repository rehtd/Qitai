package cn.qitai.hub;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import java.io.*;
import java.util.*;
import java.util.concurrent.*;
import org.json.*;

/** Process-wide queue shared by the library and Android's optional catch-up job. */
final class OfflineSync {
    private static OfflineSync instance;
    static synchronized OfflineSync get(Context context) throws IOException {
        if(instance==null) instance=new OfflineSync(context.getApplicationContext());
        return instance;
    }
    final OfflineStore store;
    private final SharedPreferences prefs;
    private final Handler main=new Handler(Looper.getMainLooper());
    private final ExecutorService worker=Executors.newSingleThreadExecutor(r->new Thread(r,"qitai-projects"));
    private final Map<String,Task> tasks=new LinkedHashMap<>();
    private volatile Runnable listener;

    private OfflineSync(Context context) throws IOException {
        prefs=HubApi.prefs(context);
        String key=BuildInfo.UNIVERSAL?prefs.getString("serverKey",""):BuildInfo.UPDATE_KEY;
        store=new OfflineStore(context.getFilesDir(),key);
        worker.execute(store::discardExpiredPartials);
    }
    void listen(Runnable callback) {listener=callback;}
    void detach(Runnable callback) {if(listener==callback)listener=null;}

    interface Confirm {
        void ask(String name,long size,long missing,Runnable accept,Runnable decline);
    }
    private static final class Task {
        final String id;
        final HubApi owner;
        volatile HubApi api;
        volatile boolean busy=true,cancelled;
        volatile String error="",name="";
        volatile long received,total,tick;
        Task(String id,HubApi api){this.id=id;this.owner=this.api=api;}
    }

    boolean installed(String id){
        JSONArray list=store.list();
        for(int i=0;i<list.length();i++){
            JSONObject row=list.optJSONObject(i);
            if(row!=null && id.equals(row.optString("id")))return true;
        }
        return false;
    }

    JSONArray rows(){
        JSONArray rows=store.list();
        Set<String> listed=new HashSet<>();
        synchronized(this){
            try{
                for(int i=0;i<rows.length();i++) listed.add(rows.getJSONObject(i).getString("id"));
                for(Task task:tasks.values()) if(!listed.contains(task.id))
                    rows.put(new JSONObject().put("id",task.id).put("name",task.name));
                for(int i=0;i<rows.length();i++){
                    JSONObject row=rows.getJSONObject(i);
                    Task task=tasks.get(row.getString("id"));
                    if(task!=null) row.put("busy",task.busy).put("error",task.error)
                            .put("received",task.received).put("total",task.total);
                }
            }catch(JSONException ignored){}
        }
        return rows;
    }

    private void changed(){
        main.post(()->{Runnable callback=listener;if(callback!=null)callback.run();});
    }

    private boolean current(Task task){
        return !task.cancelled && !task.owner.cancelled() && !task.api.cancelled()
                && task.owner.token.equals(prefs.getString("token",""));
    }

    /** The signed manifest remains valid across a move to another verified origin. */
    private HubApi transport(Task task,boolean fresh) throws IOException {
        if(!current(task))throw new InterruptedIOException();
        if(fresh || !Routes.trusted(prefs,task.api.base)){
            HubApi selected=Routes.resolve(prefs,fresh);
            if(!current(task) || !selected.token.equals(task.owner.token))throw new InterruptedIOException();
            if(!selected.base.equals(task.api.base))task.api=selected;
        }
        if(!current(task))throw new InterruptedIOException();
        return task.api;
    }

    private String manifest(Task task,String nonce) throws Exception {
        // This is a read. A connection reset can be followed by another short
        // body during a handover. Keep the challenge and verify the route anew.
        // Never retry rejection, cancellation or a failed signature check.
        long started=SystemClock.elapsedRealtime();
        for(int attempt=0;;attempt++){
            HubApi selected=transport(task,attempt>0);
            try{
                return selected.projectManifest(task.id,nonce,attempt>0);
            }catch(java.net.SocketTimeoutException | java.net.SocketException |
                    java.net.ProtocolException | EOFException interrupted){
                if(attempt>=3 || !current(task)
                        || SystemClock.elapsedRealtime()-started>=24000L)throw interrupted;
                android.util.Log.i("QitaiOffline","Manifest retry "+(attempt+1)+": "
                        +interrupted.getClass().getSimpleName());
                Thread.sleep(180L<<attempt);
            }
        }
    }

    private synchronized Task reserve(String id,HubApi api){
        Task older=tasks.get(id);
        if(older!=null && older.busy)return null;
        Task task=new Task(id,api);
        tasks.put(id,task);
        return task;
    }

    private synchronized void finish(Task task,String error) {
        if(tasks.get(task.id)!=task)return;
        if(error.isEmpty() || task.cancelled)tasks.remove(task.id);
        else {task.error=error;task.busy=false;}
        changed();
    }

    void request(String id,Confirm confirm) throws IOException {
        HubApi api=new HubApi(prefs.getString("base",""),prefs.getString("token",""));
        Task task=reserve(id,api);
        if(task==null)return;
        changed();
        worker.execute(()->prepare(task,confirm));
    }

    private void prepare(Task task,Confirm confirm){
        try {
            if(!current(task)){finish(task,"");return;}
            String nonce=UUID.randomUUID().toString().replace("-","");
            String envelope=manifest(task,nonce);
            if(confirm==null){transfer(task,nonce,envelope);return;}
            JSONObject info=store.inspect(task.id,nonce,envelope);
            task.name=info.getString("name");
            long size=info.getLong("size"),missing=info.getLong("missing");
            main.post(()->{
                if(!current(task)){finish(task,"");return;}
                confirm.ask(task.name,size,missing,
                        ()->worker.execute(()->transfer(task,nonce,envelope)),
                        ()->finish(task,""));
            });
        }catch(Exception error){fail(task,error);}
    }

    private void transfer(Task task,String nonce,String envelope){
        try{
            if(!current(task)){finish(task,"");return;}
            store.sync(task.id,nonce,envelope,(path,sha)->{
                return transport(task,false).projectFile(task.id,path,sha);
            },(received,total)->{
                task.received=received;task.total=total;
                long now=SystemClock.elapsedRealtime();
                if(now-task.tick>350){
                    task.tick=now;changed();
                }
            });
            // Keep using the original WebView origin for storage after switching networks.
            String key="offlineHost."+task.id;
            if(current(task) && !prefs.contains(key))prefs.edit().putString(key,android.net.Uri.parse(task.owner.base).getHost()).apply();
            finish(task,"");
        }catch(Exception error){fail(task,error);}
    }

    private void fail(Task task,Exception error){
        // Safe diagnostic for QA and support. Never include a request, URL, token or path.
        android.util.Log.w("QitaiOffline","Sync failed: "+error.getClass().getSimpleName());
        String message=error.getMessage();
        if(error instanceof HubApi.Unpaired)message="请重新配对电脑后再同步。";
        else if(error instanceof EOFException || error instanceof java.net.ProtocolException)
            message="电脑返回的数据不完整，请重新检查更新。";
        else if(error instanceof java.net.SocketException || error instanceof java.net.SocketTimeoutException)
            message="电脑暂时无法连接，稍后自动重试。";
        else if(message==null || message.length()>160 || !message.matches("(?s).*[\\u4e00-\\u9fff].*"))
            message="下载未完成，请检查电脑连接和可用空间。";
        finish(task,message);
    }

    /** Only installed projects are eligible for automatic updates. */
    void checkAll(HubApi api,Runnable done){
        worker.execute(()->{
            try{
                JSONArray installed=store.list();
                for(int i=0;i<installed.length();i++){
                    if(api.cancelled())break;
                    JSONObject row=installed.optJSONObject(i);
                    if(row==null)continue;
                    Task task=reserve(row.optString("id"),api);
                    if(task==null)continue;
                    prepare(task,null);
                }
            }finally{main.post(done);}
        });
    }

    synchronized void cancel(String id){
        Task task=tasks.get(id);
        if(task==null || !task.busy)return;
        task.cancelled=true;
        new Thread(task.api::cancel,"qitai-cancel-download").start();
        finish(task,"");
        worker.execute(()->{
            try{store.discardPartial(id);}
            catch(IOException ignored){} // Retry cleanup on the next launch.
        });
    }
    void remove(String id) throws IOException {
        cancel(id);
        Task task=reserve(id,new HubApi(prefs.getString("base",""),prefs.getString("token","")));
        if(task==null)return;
        // Serialize removal after an in-flight transfer so it cannot silently reinstall.
        worker.execute(()->{
            try{store.remove(id);finish(task,"");}
            catch(IOException ex){fail(task,ex);}
        });
    }
}

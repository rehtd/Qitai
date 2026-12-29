package cn.qitai.hub;

import android.app.job.*;
import android.content.*;
import android.os.Handler;
import android.os.Looper;
import java.util.concurrent.TimeUnit;

/** Optional system-scheduled catch-up while the UI isn't on screen. */
public final class UpdateJob extends JobService {
    private static final int ID=87271;
    private volatile HubApi client;
    private volatile JobParameters running;

    static void schedule(Context ctx) {
        JobScheduler scheduler=ctx.getSystemService(JobScheduler.class);
        SharedPreferences prefs=HubApi.prefs(ctx);
        if (!prefs.getBoolean("background",false) || !prefs.contains("token")) {
            scheduler.cancel(ID);
        } else if (scheduler.getPendingJob(ID)==null) {
            JobInfo info=new JobInfo.Builder(ID,new ComponentName(ctx,UpdateJob.class))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setPeriodic(TimeUnit.MINUTES.toMillis(30)).build();
            scheduler.schedule(info);
        }
    }
    @Override public boolean onStartJob(JobParameters params) {
        SharedPreferences prefs=HubApi.prefs(this);
        if (!prefs.getBoolean("background",false) || !prefs.contains("token")) return false;
        String device=prefs.getString("token","");
        running=params;
        Runnable done=()->{
            if(running==params){
                running=null;
                client=null;
                jobFinished(params,false);
            }
        };
        new Thread(()->{
            try {
                // The HTTPS issuer has no dependency on a live pairing route.
                // Never give the issuer client the computer's device token.
                if("publisher".equals(HubApi.source(prefs))){
                    try {
                        HubApi feed=HubApi.feedClient();
                        synchronized(this){
                            if(running!=params || !prefs.getBoolean("background",false)
                                    || !device.equals(prefs.getString("token","")))throw new java.io.InterruptedIOException();
                            client=feed;
                        }
                        BundleStore target=HubApi.store(this);
                        if(running==params && "publisher".equals(HubApi.source(prefs)))feed.publisher(target);
                    }catch(Exception ignored){/* Project synchronization can still succeed. */}
                    if(running!=params)throw new java.io.InterruptedIOException();
                }
                HubApi api=Routes.resolve(prefs,true);
                synchronized(this){
                    if(running!=params)return;
                    if(!device.equals(api.token) || !prefs.getBoolean("background",false))
                        throw new java.io.InterruptedIOException();
                    client=api;
                }
                try { if("pc".equals(HubApi.source(prefs)))api.check(HubApi.store(this),false); }
                catch(HubApi.Unpaired revoked){throw revoked;}
                catch(Exception ignored) { /* An app update failure need not block project sync. */ }
                if(running==params && !api.cancelled() && prefs.getBoolean("background",false)){
                    OfflineSync.get(this).checkAll(api,done);
                    return;
                }
            } catch(Exception offline) { /* Retry on the next scheduled check. */ }
            new Handler(Looper.getMainLooper()).post(done);
        },"qitai-update-job").start();
        return true;
    }
    @Override public synchronized boolean onStopJob(JobParameters params) {
        running=null;
        HubApi active=client;
        client=null;
        if(active!=null) new Thread(active::cancel).start();
        return false;
    }
}

package cn.qitai.hub;

import android.app.*;
import android.app.job.*;
import android.content.*;
import android.os.*;
import org.json.JSONObject;
import java.util.List;
import java.util.concurrent.*;

/** Poll signed release information only for opted-in records. Never downloads an upgrade. */
public final class ShareJob extends JobService {
    private static final int ID=87273;
    private static final String CHANNEL="share-updates";
    private Future<?> current;
    private int generation;

    private static SharedPreferences settings(Context c){return c.getSharedPreferences("share-receipt",MODE_PRIVATE);}
    static void schedule(Context c){
        JobScheduler jobs=c.getSystemService(JobScheduler.class);
        if(!settings(c).getBoolean("subscriptions",false))jobs.cancel(ID);
        else if(jobs.getPendingJob(ID)==null){
            JobInfo plan=new JobInfo.Builder(ID,new ComponentName(c,ShareJob.class))
                    .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                    .setPersisted(true).setPeriodic(TimeUnit.MINUTES.toMillis(15)).build();
            jobs.schedule(plan);
        }
    }
    static void reschedule(Context c,ShareStore shelf) throws Exception {
        settings(c).edit().putBoolean("subscriptions",shelf.subscriptions()).apply();
        schedule(c);
    }
    static boolean allowed(Context ctx){
        NotificationManager mgr=ctx.getSystemService(NotificationManager.class);
        NotificationChannel channel=mgr.getNotificationChannel(CHANNEL);
        return mgr.areNotificationsEnabled()&&(channel==null||channel.getImportance()!=NotificationManager.IMPORTANCE_NONE);
    }
    static boolean remind(Context ctx,String id,int rev){
        if(!allowed(ctx))return false;
        NotificationManager mgr=ctx.getSystemService(NotificationManager.class);
        NotificationChannel channel=new NotificationChannel(CHANNEL,"分享版本提醒",NotificationManager.IMPORTANCE_DEFAULT);
        channel.setLockscreenVisibility(Notification.VISIBILITY_PRIVATE);
        mgr.createNotificationChannel(channel);
        Intent open=new Intent(ctx,ReceivedActivity.class).setAction("share.update."+id);
        PendingIntent click=PendingIntent.getActivity(ctx,0,open,PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
        Notification notification=new Notification.Builder(ctx,CHANNEL).setSmallIcon(android.R.drawable.ic_dialog_info)
                .setContentTitle("收藏的分享有更新").setContentText("新版本 v"+rev+" · 点按查看变更，确认后再保存")
                .setOnlyAlertOnce(true).setAutoCancel(true).setContentIntent(click).setVisibility(Notification.VISIBILITY_PRIVATE).build();
        mgr.notify("share-"+id,ID,notification);return true;
    }
    static void clear(Context c,String id){
        c.getSystemService(NotificationManager.class).cancel("share-"+id,ID);
    }
    @Override public boolean onStartJob(JobParameters params){
        final int run=++generation;
        current=ShareStore.WORKER.submit(()->{
            try{
                ShareStore shelf=new ShareStore(getNoBackupFilesDir());
                List<JSONObject> items=shelf.items();
                int count=items.size(),start=settings(this).getInt("offset",0);
                long end=SystemClock.elapsedRealtime()+60000;
                for(int i=0;i<count&&SystemClock.elapsedRealtime()<end;i++){
                    ShareProtocol.running();
                    int pos=(start+i)%count;
                    JSONObject row=items.get(pos);
                    settings(this).edit().putInt("offset",pos+1).apply();
                    if(!row.optBoolean("subscribed")||row.optBoolean("stopped"))continue;
                    try{shelf.check(row.getString("id"),false,(id,rev)->remind(this,id,rev));}
                    catch(Exception offline){/* keep independent copies, retry later */}
                }
                settings(this).edit().putBoolean("subscriptions",shelf.subscriptions()).apply();
            }catch(Exception unavailable){/* unreadable shelf: never reset it */}
            finally{
                new Handler(Looper.getMainLooper()).post(()->{
                    if(run==generation){current=null;jobFinished(params,false);schedule(this);}
                });
            }
        });
        return true;
    }
    @Override public boolean onStopJob(JobParameters params){
        generation++;
        if(current!=null)current.cancel(true);
        current=null;
        return true;
    }
}

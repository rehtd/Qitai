package cn.qitai.hub;

import android.app.job.*;
import android.content.*;
import android.os.Handler;
import android.os.Looper;
import java.util.concurrent.TimeUnit;

/** Opt-in, OS scheduled. No permanent foreground service or vendor push dependency. */
public final class MessageJob extends JobService {
    private static final int ID=87272;
    private Messages worker;

    private static boolean enabled(Context ctx){
        SharedPreferences prefs=HubApi.prefs(ctx);
        return prefs.contains("token") && prefs.contains(Messages.ENABLED) && Messages.permitted(ctx);
    }

    static void schedule(Context ctx){
        JobScheduler scheduler=ctx.getSystemService(JobScheduler.class);
        if(!enabled(ctx))scheduler.cancel(ID);
        else if(scheduler.getPendingJob(ID)==null){
            JobInfo info=new JobInfo.Builder(ID,new ComponentName(ctx,MessageJob.class))
                    .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY).setPersisted(true)
                    .setPeriodic(TimeUnit.MINUTES.toMillis(15)).build();
            scheduler.schedule(info);
        }
    }

    @Override public boolean onStartJob(JobParameters params){
        if(!enabled(this))return false;
        Messages task=new Messages(this);
        worker=task;
        new Thread(()->{
            try{task.sync(()->{},true);}
            finally{
                new Handler(Looper.getMainLooper()).post(()->{
                    if(worker==task){worker=null;jobFinished(params,false);}
                });
            }
        },"qitai-message-job").start();
        return true;
    }

    @Override public boolean onStopJob(JobParameters params){
        if(worker!=null){worker.stop();worker=null;}
        return false;
    }
}

package cn.qitai.hub;

import android.app.job.JobScheduler;
import android.content.*;
import android.database.Cursor;
import android.net.Uri;
import android.os.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.UUID;
import org.json.JSONObject;

/** Private URI with a single read, explicit receiver certificate pin and short grant. */
public final class MoveProvider extends ContentProvider {
    static final String PREFIX="content://cn.qitai.hub.move/transfer/";
    private static Uri issued;
    private static long until;
    private static boolean consumed,complete;
    static synchronized Uri allow(){
        issued=Uri.parse(PREFIX+UUID.randomUUID());
        until=SystemClock.elapsedRealtime()+90000;
        consumed=false;complete=false;
        return issued;
    }
    @Override public boolean onCreate(){return true;}
    @Override public String getType(Uri uri){return "application/octet-stream";}
    @Override public Cursor query(Uri u,String[] p,String s,String[] a,String order){return null;}
    @Override public Uri insert(Uri u,ContentValues values){return null;}
    @Override public int delete(Uri u,String s,String[] a){return 0;}

    private boolean permitted(Uri u){
        return !BuildInfo.UNIVERSAL && u.equals(issued) &&
            MoveActivity.TARGET.equals(getCallingPackage()) && MoveActivity.trusted(getContext());
    }

    @Override public int update(Uri u,ContentValues v,String s,String[] a){
        synchronized(MoveProvider.class){
            if(!permitted(u) || !complete || !consumed)return 0;
            issued=null;
        }
        Context c=getContext();
        c.getSharedPreferences("migration",0).edit().putBoolean("done",true).apply();
        c.getSystemService(JobScheduler.class).cancelAll();
        c.revokeUriPermission(u,Intent.FLAG_GRANT_READ_URI_PERMISSION|Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
        return 1;
    }

    @Override public ParcelFileDescriptor openFile(Uri u,String mode) throws FileNotFoundException {
        synchronized(MoveProvider.class){
            if(!"r".equals(mode)||!permitted(u)||consumed||SystemClock.elapsedRealtime()>until)
                throw new FileNotFoundException();
            consumed=true;
        }
        try {
            ParcelFileDescriptor[] pipe=ParcelFileDescriptor.createReliablePipe();
            final Context c=getContext();
            new Thread(()->{
                try{
                    JSONObject header=new JSONObject().put("serverKey",BuildInfo.UPDATE_KEY);
                    for(String name:MoveClient.PREFS){
                        JSONObject data=new JSONObject();
                        for(java.util.Map.Entry<String,?> e:c.getSharedPreferences(name,0).getAll().entrySet()){
                            Object value=e.getValue();
                            if(!(value instanceof String || value instanceof Boolean ||
                                    value instanceof Integer || value instanceof Long))continue;
                            String type=value instanceof Long?"l":value instanceof Integer?"i":value instanceof Boolean?"b":"s";
                            data.put(e.getKey(),new JSONObject().put("t",type).put("v",value));
                        }
                        header.put(name,data);
                    }
                    OutputStream out=new ParcelFileDescriptor.AutoCloseOutputStream(pipe[1]);
                    MoveClient.archive(c).write(out,header.toString().getBytes(StandardCharsets.UTF_8));
                    synchronized(MoveProvider.class){if(u.equals(issued))complete=true;}
                    out.close();
                }catch(Exception failed){
                    try{pipe[1].closeWithError("未能读取原应用数据");}catch(Exception ignored){}
                }
            },"qitai-private-copy").start();
            return pipe[0];
        } catch(IOException error){throw new FileNotFoundException();}
    }
}

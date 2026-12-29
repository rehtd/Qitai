package cn.qitai.hub;

import android.app.*;
import android.content.*;
import android.content.pm.*;
import android.net.Uri;
import android.os.*;
import android.view.*;
import android.widget.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import org.json.JSONObject;

/** Cold-start handoff. The old UID keeps all files and credentials as a fallback. */
final class MoveClient {
    static final int REQUEST=2301;
    static final String[] PREFS={"qitai","share-receipt","share-clipboard-v1"};
    static final String COMMITTED="importedFromLegacy23";
    private static final String OLD="cn.qitai.hub";
    private static final ComponentName SOURCE=new ComponentName(OLD,OLD+".MoveActivity");
    private static volatile boolean working;
    private static boolean fallback;

    static MoveArchive archive(Context c) throws IOException {
        return new MoveArchive(c.getFilesDir(),c.getNoBackupFilesDir(),new File(c.getDataDir(),"app_webview/Default"));
    }
    static boolean available(Context c){
        if(!BuildInfo.UNIVERSAL)return false;
        try{
            PackageManager packages=c.getPackageManager();
            ProviderInfo provider=packages.resolveContentProvider("cn.qitai.hub.move",0);
            return provider!=null && OLD.equals(provider.packageName) && !provider.exported
                    && packages.getActivityInfo(SOURCE,0).exported;
        }catch(Exception unavailable){return false;}
    }
    static boolean welcome(MainActivity owner,SharedPreferences prefs){
        if(BuildInfo.UNIVERSAL){
            try{
                MoveArchive model=archive(owner);
                if(model.unfinished() && !working)model.finish(prefs.getBoolean(COMMITTED,false));
            }catch(IOException ex){
                new AlertDialog.Builder(owner).setTitle("上次迁移被中断")
                    .setMessage("无法恢复临时目录。旧应用原件仍保留，请检查手机存储后重试。")
                    .setCancelable(false).setPositiveButton("关闭",(d,w)->owner.finish()).show();
                return true;
            }
            return false;
        }
        if(BuildInfo.MOVE_CERT.isEmpty()||fallback)return false;
        boolean done=owner.getSharedPreferences("migration",0).getBoolean("done",false);
        boolean installed=MoveActivity.trusted(owner);
        String base=prefs.getString("base","");
        String tip=done?"数据已复制。以后请打开新栖台，旧版仅作备份。":
            "1  安装新版栖台，保留旧版。\n2  在新栖台点「从旧版迁移」，确认复制。\n3  核对项目、进度与消息，再决定是否保留旧版。";
        new AlertDialog.Builder(owner).setTitle(done?"已迁移至新栖台":"栖台 · 升级助手")
            .setMessage(tip+"\n\n若新栖台已有数据，迁移将自动停止，不会覆盖。")
            .setPositiveButton(installed?"打开新栖台":"下载新栖台",(d,w)->{
                try{
                    if(installed){
                        owner.startActivity(new Intent().setClassName(MoveActivity.TARGET,OLD+".MainActivity")
                            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                    }else{
                        try{
                            owner.getPackageManager().getPackageInfo(MoveActivity.TARGET,0);
                            owner.toast("请先从原发行方更新栖台。签名或版本不符时无法迁移。");
                        }catch(PackageManager.NameNotFoundException missing){
                            owner.external(Uri.parse(HubApi.origin(base)+"/android/Qitai-Universal.apk"));
                        }
                    }
                }catch(Exception ex){owner.toast("请用原电脑的「连接手机」页面下载新版栖台。");}
                owner.finish();
            })
            .setNegativeButton("暂用旧版",(d,w)->{fallback=true;owner.recreate();})
            .setOnCancelListener(d->owner.finish()).show();
        return true;
    }

    private static void unbound(Context c) throws IOException {
        SharedPreferences p=HubApi.prefs(c);
        if(p.contains("serverKey")||p.contains("token")||p.getBoolean(COMMITTED,false))
            throw new IOException("新栖台已有配对或迁移记录，不能覆盖。");
    }
    static void begin(MainActivity owner){
        if(working)return;
        try{
            unbound(owner);archive(owner).empty();
            if(!available(owner))throw new IOException("请先升级原专属版。");
            new AlertDialog.Builder(owner).setTitle("从旧版迁移")
                .setMessage("请确认这部手机上安装的是你原来的栖台。将复制原电脑的授权与设置、项目和进度。不会上传数据，也不会清除旧版。准备好后，请在原应用再次确认。")
                .setNegativeButton("取消",null)
                .setPositiveButton("继续迁移",(d,w)->{
                    try{owner.startActivityForResult(new Intent().setComponent(SOURCE),REQUEST);}
                    catch(Exception ex){owner.toast("无法连接原应用，请先覆盖安装升级助手。");}
                }).show();
        }catch(IOException ex){owner.toast(ex.getMessage());}
    }

    private static SharedPreferences.Editor settings(Context ctx,String name,JSONObject data) throws Exception {
        SharedPreferences.Editor edit=ctx.getSharedPreferences(name,0).edit();
        for(Iterator<String> it=data.keys();it.hasNext();){
            String k=it.next();
            if(k.equals(COMMITTED)||k.equals("uiSource")||k.equals("notes")||k.equals("serverKey")
                    ||k.equals("fingerprint"))continue;
            JSONObject item=data.getJSONObject(k);
            switch(item.getString("t")){
                case "i":edit.putInt(k,item.getInt("v"));break;
                case "l":edit.putLong(k,item.getLong("v"));break;
                case "s":edit.putString(k,item.getString("v"));break;
                case "b":edit.putBoolean(k,item.getBoolean("v"));break;
                default:throw new IOException();
            }
        }
        return edit;
    }

    private static void copy(Context c,Uri uri,MoveArchive.Progress progress) throws Exception {
        MoveArchive model=archive(c);
        boolean committed=false;
        try{
            unbound(c);
            byte[] bytes;
            try(InputStream input=c.getContentResolver().openInputStream(uri)){
                if(input==null)throw new IOException();
                bytes=model.receive(input,progress);
            }
            JSONObject data=new JSONObject(new String(bytes,StandardCharsets.UTF_8));
            PairingIdentity server=new PairingIdentity(data.getString("serverKey"));
            JSONObject profile=data.getJSONObject(PREFS[0]);
            if(profile.has("token")){
                if(!profile.getJSONObject("token").getString("v").matches("[a-zA-Z0-9_-]{40,50}"))throw new IOException();
                HubApi.origin(profile.getJSONObject("base").getString("v"));
            }
            SharedPreferences.Editor main=settings(c,PREFS[0],profile)
                    .putBoolean(COMMITTED,true);
            if(profile.has("token") || new File(model.stage,"qitai-offline").exists())
                main.putString("serverKey",server.encoded).putString("fingerprint",server.fingerprint)
                    .putString("uiSource","pc");
            SharedPreferences.Editor receipts=settings(c,PREFS[1],data.getJSONObject(PREFS[1]));
            SharedPreferences.Editor clipboard=settings(c,PREFS[2],data.getJSONObject(PREFS[2]));
            unbound(c);
            model.install();
            if(!receipts.commit()||!clipboard.commit()||!main.commit())throw new IOException();
            committed=true;
            try{c.getContentResolver().update(uri,new ContentValues(),null,null);}
            catch(Exception ignored){/* Old permissions expire even without acknowledgement. */}
        }finally{model.finish(committed);}
    }
    static void receive(MainActivity owner,int code,Intent result){
        Uri uri=result==null?null:result.getData();
        if(code!=Activity.RESULT_OK||uri==null||!uri.toString().matches(
                "content://cn\\.qitai\\.hub\\.move/transfer/[a-f0-9-]{36}") || !available(owner) || working){
            owner.toast("未迁移，原数据保留。");return;
        }
        working=true;
        owner.getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        AlertDialog dialog=new AlertDialog.Builder(owner).setTitle("正在迁移项目")
            .setMessage("准备私有副本，请保持栖台打开。").setCancelable(false).show();
        ShareStore.WORKER.execute(()->{
            String message;
            boolean success=false;
            try{
                copy(owner,uri,(done,total)->owner.runOnUiThread(()->dialog.setMessage(
                    "正在复制并校验  "+done/1048576+" / "+total/1048576+" MiB\n请保持栖台打开。")));
                success=true;
                message="原应用和数据已保留。请核对离线项目、使用进度和配对。通知权限需要为新应用单独授权。";
            }catch(Exception ex){
                message="迁移未完成，原应用数据仍保留。请检查可用空间、原应用版本和手机状态，关闭两个应用后重试。";
            }
            working=false;
            final boolean ok=success;
            final String detail=message;
            owner.runOnUiThread(()->{
                if(owner.isDestroyed()||owner.isFinishing())return;
                owner.getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                dialog.dismiss();
                new AlertDialog.Builder(owner).setTitle(ok?"迁移完成":"迁移未完成")
                    .setMessage(detail).setCancelable(false)
                    .setPositiveButton(ok?"进入项目库":"返回",(d,w)->{
                        if(ok)owner.recreate();
                    }).show();
            });
        });
    }
}

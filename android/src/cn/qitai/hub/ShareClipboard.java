package cn.qitai.hub;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipDescription;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.SharedPreferences;
import android.os.PersistableBundle;

/** Called only by the native, focused manager. No background listener or JS bridge. */
final class ShareClipboard {
    private ShareClipboard(){}
    private static SharedPreferences prefs(Context ctx){
        return ctx.getSharedPreferences("share-clipboard-v1",Context.MODE_PRIVATE);
    }
    static boolean enabled(Context ctx){return prefs(ctx).getBoolean("automatic",true);}
    static void enabled(Context ctx,boolean value){prefs(ctx).edit().putBoolean("automatic",value).apply();}

    // A matching link is used only to render a confirmation. Never coerce URIs,
    // ask another app to resolve a clip or forward arbitrary text to a WebView.
    static String read(Activity activity,boolean explicit){
        if(activity.isFinishing()||activity.isDestroyed()||!activity.hasWindowFocus()
                ||!explicit&&!enabled(activity))return "";
        try{
            ClipboardManager manager=activity.getSystemService(ClipboardManager.class);
            if(manager==null||!manager.hasPrimaryClip())return "";
            ClipDescription desc=manager.getPrimaryClipDescription();
            if(!usable(desc,explicit))return "";
            SharedPreferences p=prefs(activity);
            if(!explicit&&desc.getTimestamp()>0&&desc.getTimestamp()==p.getLong("when",0))return "";
            ClipData clip=manager.getPrimaryClip();
            if(clip==null||clip.getItemCount()!=1||!usable(clip.getDescription(),explicit)
                    ||!activity.hasWindowFocus())return "";
            String link=ShareProtocol.extract(clip.getItemAt(0).getText());
            if(link.isEmpty())return "";
            // A timestamp or a one-way digest suppresses duplicates, including after restart.
            long when=clip.getDescription().getTimestamp();
            String marker=ShareProtocol.digest(link);
            if(!explicit&&when<=0&&marker.equals(p.getString("last","")))return "";
            p.edit().putLong("when",when).putString("last",marker).apply();
            return link;
        }catch(Exception unavailable){return "";}
    }
    private static boolean usable(ClipDescription desc,boolean explicit){
        if(desc==null||!desc.hasMimeType("text/*"))return false;
        PersistableBundle meta=desc.getExtras();
        return explicit||meta==null||!meta.getBoolean("android.content.extra.IS_SENSITIVE",false);
    }
}

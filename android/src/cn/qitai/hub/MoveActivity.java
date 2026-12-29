package cn.qitai.hub;

import android.app.*;
import android.app.job.JobScheduler;
import android.content.*;
import android.content.pm.*;
import android.net.Uri;
import android.os.Bundle;
import java.security.MessageDigest;
import java.util.Locale;

/** One-time consent in the originally installed package. No clipboard or external file. */
public final class MoveActivity extends Activity {
    static final String TARGET="cn.qitai.universal";

    @SuppressWarnings("deprecation")
    static boolean trusted(Context c){
        if(BuildInfo.UNIVERSAL || BuildInfo.MOVE_CERT.isEmpty())return false;
        try{
            PackageInfo pkg=c.getPackageManager().getPackageInfo(TARGET,PackageManager.GET_SIGNATURES);
            if(pkg.signatures==null || pkg.signatures.length!=1 || pkg.versionCode<8)return false;
            byte[] digest=MessageDigest.getInstance("SHA-256").digest(pkg.signatures[0].toByteArray());
            StringBuilder actual=new StringBuilder();
            for(byte b:digest)actual.append(String.format(Locale.ROOT,"%02x",b&255));
            return BuildInfo.MOVE_CERT.contentEquals(actual);
        }catch(Exception unavailable){return false;}
    }
    @Override protected void onCreate(Bundle state){
        super.onCreate(state);
        if(!TARGET.equals(getCallingPackage())||!trusted(this)){finish();return;}
        String fingerprint;
        try{fingerprint=new PairingIdentity(BuildInfo.UPDATE_KEY).fingerprint;}
        catch(Exception invalid){finish();return;}
        new AlertDialog.Builder(this).setTitle("允许复制到新栖台？")
            .setMessage("已核对接收应用签名。原电脑指纹  "+fingerprint+
                "\n\n仅在这部手机上复制配对授权、离线项目、收到的项目、网页进度、消息和设置。旧应用和原数据将保留。请保持此页面打开，勿同时运行项目。")
            .setNegativeButton("取消",(dialog,which)->finish()).setOnCancelListener(dialog->finish())
            .setPositiveButton("允许迁移",(dialog,which)->{
                if(!trusted(this)){finish();return;}
                Uri grant=MoveProvider.allow();
                Intent result=new Intent().setData(grant).addFlags(
                    Intent.FLAG_GRANT_READ_URI_PERMISSION|Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
                setResult(RESULT_OK,result);
                finish();
            }).show();
    }
}

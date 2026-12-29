package cn.qitai.hub;

import android.content.*;
import android.database.Cursor;
import android.net.Uri;
import android.provider.DocumentsContract;
import android.provider.DocumentsContract.Document;
import java.io.*;
import java.util.*;
import org.json.*;
import static cn.qitai.hub.ShareProtocol.*;

/** Only files explicitly granted by Android, or the signed asset list of a selected local copy. */
final class DirectSources {
    interface Selection { void read(DirectOffer offer) throws Exception; }
    private static void checkName(String name) throws Exception {
        require(name!=null&&!name.isEmpty()&&!name.contains("/")&&!name.contains("\\"),
                "文件提供程序未返回有效的文件名。");
    }
    private static void add(DirectOffer offer,ContentResolver resolver,Uri uri,String path) throws Exception {
        require("content".equals(uri.getScheme()),"请用系统文件选择器授权读取文件。");
        offer.add(path,null,()->resolver.openInputStream(uri));
    }
    static Selection files(ContentResolver resolver,List<Uri> uris,boolean project){
        return o->{
            o.projectOnly=project;
            require(!uris.isEmpty()&&uris.size()<=6000,"请选取 1 至 6000 个文件。");
            for(Uri uri:uris){
                require(uri!=null&&"content".equals(uri.getScheme()),"不支持此文件地址。");
                try(Cursor c=resolver.query(uri,new String[]{Document.COLUMN_DISPLAY_NAME},null,null,null)){
                    require(c!=null&&c.moveToFirst(),"无法读取文件名。");
                    String name=c.getString(0);checkName(name);
                    if(uris.size()==1)o.title=name;
                    add(o,resolver,uri,name);
                }
            }
        };
    }
    static Selection tree(ContentResolver resolver,Uri uri,boolean project){
        return o->{
            o.projectOnly=project;
            valid("content".equals(uri.getScheme())&&DocumentsContract.isTreeUri(uri));
            String root=DocumentsContract.getTreeDocumentId(uri);
            o.title="文件夹分享";
            try(Cursor c=resolver.query(DocumentsContract.buildDocumentUriUsingTree(uri,root),
                    new String[]{Document.COLUMN_DISPLAY_NAME},null,null,null)){
                if(c!=null&&c.moveToFirst()&&c.getString(0)!=null)o.title=c.getString(0);
            }
            walk(o,resolver,uri,root,"",new HashSet<>(),new int[]{0});
        };
    }
    private static void walk(DirectOffer offer,ContentResolver resolver,Uri uri,String id,String prefix,
                             Set<String> seen,int[] count) throws Exception {
        require(seen.add(id)&&seen.size()<=6000,"目录层次重复或数量过多。");
        String[] fields={Document.COLUMN_DOCUMENT_ID,Document.COLUMN_DISPLAY_NAME,Document.COLUMN_MIME_TYPE};
        try(Cursor c=resolver.query(DocumentsContract.buildChildDocumentsUriUsingTree(uri,id),fields,null,null,null)){
            require(c!=null,"无法读取此目录。");
            while(c.moveToNext()){
                running();
                require(++count[0]<=12000,"目录过大，请选择更小的文件夹。");
                String child=c.getString(0),name=c.getString(1);checkName(name);
                String path=prefix+name;
                if(!DirectOffer.allowed(path)){offer.skipped++;continue;}
                if(Document.MIME_TYPE_DIR.equals(c.getString(2)))walk(offer,resolver,uri,child,path+"/",seen,count);
                else add(offer,resolver,DocumentsContract.buildDocumentUriUsingTree(uri,child),path);
            }
        }
    }
    static Selection saved(File home,String id){
        return o->{
            ShareStore.Saved item=new ShareStore(home).saved(id,"");
            require(item!=null&&!item.dirty(),"副本已变化或损坏，请先核对。");
            JSONObject m=item.manifest;
            o.title=m.getString("title");o.entry=m.getString("entry");o.spa=m.getBoolean("spa");
            o.projectOnly="web".equals(m.getString("kind"));
            JSONArray rows=m.getJSONArray("files");
            for(int i=0;i<rows.length();i++){
                JSONObject row=rows.getJSONObject(i);
                o.add(row.getString("path"),row.getString("sha256"),()->new FileInputStream(ShareStore.file(item.directory,row)));
            }
        };
    }
    static Selection offline(OfflineStore store,String id){
        return o->{
            try(OfflineStore.Snapshot s=store.open(id)){
                o.projectOnly=true;o.title=s.name;o.entry=s.entry;o.spa=s.singlePage();
                for(String path:s.paths())o.add(path,s.checksum(path),()->s.request("/"+path,null).body);
            }
        };
    }
}

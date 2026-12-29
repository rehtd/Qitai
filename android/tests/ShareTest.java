package cn.qitai.hub;

import org.json.*;
import java.io.*;
import java.nio.file.*;
import java.util.*;
import static cn.qitai.hub.ShareProtocol.*;

public final class ShareTest {
    interface Op { void run() throws Exception; }
    static void fail(Op op) throws Exception {
        try{op.run();}catch(Exception expected){return;}
        throw new AssertionError("Unsafe operation accepted");
    }
    // Export the Android protocol responses for an independent desktop check.
    static void export(File dir,String name,DirectOffer offer,String work) throws Exception {
        JSONObject result=new JSONObject().put("package",offer.pkg).put("work",work).put("hash",offer.hash);
        Files.write(new File(dir,name+".json").toPath(),result.toString().getBytes("UTF-8"));
    }
    static void selection(File temp) throws Exception {
        DirectOffer.Source content=()->new ByteArrayInputStream("<h1>Demo</h1>".getBytes("UTF-8"));
        try(DirectOffer one=new DirectOffer(temp)){
            one.projectOnly=true;
            one.add("练习.HTM",null,content);
            one.add("README.md",null,()->{throw new AssertionError("must skip non-web content");});
            one.add("token.txt",null,()->{throw new AssertionError("must skip private content");});
            one.finishSelection("");
            assert one.unsupported==1&&one.skipped==1&&one.rows.length()==1;
            assert one.asWeb()&&one.entry.equals("练习.HTM");
            String work=DirectOffer.work();
            one.sign(DirectOffer.identity(),work,1,"中文练习",true);
            export(temp,"single",one,work);
        }
        try(DirectOffer many=new DirectOffer(temp)){
            many.projectOnly=true;
            many.add("english.html",null,content);
            many.add("français.html",null,content);
            many.add("assets/internal.htm",null,content);
            many.finishSelection("");
            assert many.entry.isEmpty()&&many.pages.size()==2&&!many.asWeb();
            fail(()->many.sign(DirectOffer.identity(),DirectOffer.work(),1,"choose",true));
            many.finishSelection("français.html");
            assert many.asWeb()&&many.entry.equals("français.html");
            String work=DirectOffer.work();
            many.sign(DirectOffer.identity(),work,2,"Lesson",true);
            export(temp,"multi",many,work);
            fail(()->many.finishSelection("removed.html"));
        }
        try(DirectOffer conventional=new DirectOffer(temp)){
            conventional.projectOnly=true;
            conventional.add("about.html",null,content);
            conventional.add("index.html",null,content);
            conventional.finishSelection("");
            assert conventional.entry.equals("index.html");
        }
        try(DirectOffer folder=new DirectOffer(temp)){
            folder.projectOnly=true;
            folder.add("notes.txt",null,content);
            fail(()->folder.finishSelection(""));
        }
        try(DirectOffer ordinary=new DirectOffer(temp)){
            ordinary.add("index.html",null,content);
            ordinary.finishSelection("");
            assert !ordinary.asWeb();
            String work=DirectOffer.work();
            ordinary.sign(DirectOffer.identity(),work,1,"Document",false);
            export(temp,"ordinary",ordinary,work);
        }
        System.out.println("PASS project selection, custom entry, duplicate-safe signing and regular files");
    }
    public static void main(String[] args) throws Exception {
        String link=new String(Files.readAllBytes(Paths.get(args[1])),"UTF-8");
        ShareProtocol net=new ShareProtocol(link);
        String id=net.id;
        File base=new File(args[2]);
        ShareStore store=new ShareStore(base);
        ShareStore.Progress progress=(i,n,b)->{};
        if(args[0].equals("start")){
            selection(base);
            File media=Files.createTempDirectory(base.toPath(),"lesson-").toFile();
            byte[] lesson=new byte[1048576];
            String contentHash=hash(lesson);
            JSONObject audio=new JSONObject().put("path","audio/lesson.mp3")
                    .put("sha256",contentHash).put("size",lesson.length);
            JSONObject info=new JSONObject().put("files",new JSONArray().put(audio));
            Path blob=media.toPath().resolve(contentHash);
            Files.write(blob,lesson);
            ShareStore.Saved playback=new ShareStore.Saved(media,info,true);
            assert !playback.dirty();
            lesson[lesson.length-1]=1;
            Files.write(blob,lesson);
            // An unrequested media file of the right length must never be sent
            // to the WebView if it changed after opening the application.
            fail(()->playback.checkedFile(audio));
            fail(()->playback.checkedFile(audio));
            assert new ShareStore.Saved(media,info).dirty();
            lesson[lesson.length-1]=0;
            Files.write(blob,lesson);
            assert playback.checkedFile(audio).equals(blob.toFile());
            assert !new ShareStore.Saved(media,info).dirty();
            Files.delete(blob);
            assert new ShareStore.Saved(media,info,true).dirty();
            Files.delete(media.toPath());
            String text="【栖台分享】\n"+link+"\n复制后打开栖台。";
            assert extract(text).equals(link);
            assert extract("链接："+link+"。").equals(link);
            assert extract("「"+link+"」").equals(link);
            assert extract(link+"\n"+link).equals(link);
            assert extract(link+" "+link.replace("127.0.0.1","10.1.1.2")).isEmpty();
            assert extract(link+"abc").isEmpty();
            assert extract("https://example.test/redirect?target="+link).isEmpty();
            assert extract(link.split("#")[0]).isEmpty();
            assert extract("一般的非分享内容").isEmpty();
            assert extract(new String(new char[4097])+link).isEmpty();
            for(String bad:new String[]{link+"?x",link.replace("127.0.0.1","example.org"),
                    link.replace("127.0.0.1","127.0.0.1@elsewhere"),link.replace("/s/","/api/"),
                    link.replace("127.0.0.1","169.254.169.254"),link.replace("127.0.0.1","127.1")})
                fail(()->new ShareProtocol(bad));
            for(String bad:new String[]{"../a","/b","\\url","C:ads","﹒﹒/x","con.txt","a//b","a/./x","hello\u202ebin"})
                fail(()->safe(bad));
            fail(()->store.inspect(link,"wrong"));
            ShareStore.Preview firstVisit=new ShareStore(base).inspect(link,"password1");
            assert new ShareStore(base).items().isEmpty();
            ShareStore.Preview preview=store.inspect(link,"password1");
            assert preview.record.getString("session").equals(firstVisit.record.getString("session"));
            fail(()->store.importCopy(preview,true,"不要保留",(i,n,b)->{throw new IllegalStateException();}));
            assert store.items().isEmpty()&&new ShareStore(base).items().isEmpty();
            assert store.library().length()==0;
            JSONObject item=store.remember(preview,true,"收藏");
            assert item.getJSONObject("latest").getInt("count")==3;
            assert store.subscriptions();
            assert new ShareStore(base).items().size()==1;
            ShareStore.Plan plan=store.diff(id);
            assert plan.added.size()==3&&!plan.dirty();
            ShareStore.Preview latest=store.inspect(link,"password1");
            int[] retries={0};
            JSONObject saved=store.importCopy(latest,true,"收藏",new ShareStore.Progress(){
                public void update(int index,int count,long bytes){}
                public void retry(int index,int attempt,String reason){retries[0]++;}
            });
            assert retries[0]==1 : "Truncated GET must retry exactly once";
            assert saved.getJSONObject("copies").getJSONObject(saved.getString("current")).getLong("bytes")==5;
            assert saved.getJSONObject("copies").length()==1;
            assert store.library().length()==1&&store.library().getJSONObject(0).getString("title").equals("跨平台");
            assert !store.library().toString().contains(net.secret);
            assert !store.library().toString().contains(saved.getString("session"));
            fail(()->store.importCopy(latest,true,"重复",progress));
            fail(()->store.importCopy(store.inspect(link,"password1"),true,"重复",progress));
            assert store.library().length()==1&&new ShareStore(base).get(id).getJSONObject("copies").length()==1;
            assert store.diff(id).sameVersion();
            JSONObject pkg=plan.remote.getJSONObject("package");
            String expected=plan.remote.getString("hash");
            fail(()->verify(pkg,net.work,"new identity",expected));
            fail(()->verify(pkg,net.work,"",expected+"1"));
            fail(()->verify(pkg.put("signature","AA=="),net.work,"",expected));
        }else if(args[0].equals("renew")){
            assert store.get(id).getJSONObject("policy").getLong("expires")>0;
            assert store.check(id,false,(k,v)->{throw new AssertionError("Unexpected update");})==null;
            JSONObject renewed=new ShareStore(base).get(id);
            assert renewed.getJSONObject("policy").getLong("expires")==0;
            assert renewed.getJSONObject("latest").getInt("revision")==1;
            assert renewed.getJSONObject("copies").length()==1;
        }else if(args[0].equals("update")){
            int[] reminders={0};
            ShareStore.Reminder notify=(k,v)->{reminders[0]++;return true;};
            store.check(id,false,notify);
            store.check(id,false,notify);
            assert reminders[0]==1;
            String first=store.get(id).getString("current");
            ShareStore.Plan plan=store.diff(id);
            assert plan.bytes==5&&plan.changed.size()==1;
            long[] bytes={0};
            String sha=plan.remote.getString("hash");
            fail(()->store.save(id,sha,false,(i,n,b)->{if(b==5)throw new IllegalStateException();}));
            assert new ShareStore(base).get(id).getString("current").equals(first);
            JSONObject x=store.save(id,sha,false,(i,n,b)->bytes[0]=b);
            // The verified 5-byte blob survived the cancellation. No bytes fetched again.
            assert bytes[0]==0&&x.getJSONObject("copies").length()==2;
            assert x.getJSONObject("copies").getJSONObject(x.getString("current")).getLong("bytes")==0;
            assert !store.saved(id,"").dirty();
            String second=x.getString("current");
            assert store.restore(id,first).getString("current").equals(first);
            assert store.library().getJSONObject(0).getInt("revision")==1;
            assert store.library().getJSONObject(0).getBoolean("newer");
            ShareStore.Saved old=store.saved(id,first);
            File edited=ShareStore.file(old.directory,old.manifest.getJSONArray("files").getJSONObject(0));
            Files.write(edited.toPath(),new byte[]{1,2});
            assert store.diff(id).dirty();
            fail(()->store.save(id,sha,false,progress));
            assert store.save(id,sha,true,progress).getJSONObject("copies").length()==3;
            assert Files.size(edited.toPath())==2;
            fail(()->store.restore(id,first));
            store.restore(id,second);
        }else if(args[0].equals("offline")){
            assert !store.saved(id,"").dirty();
            assert store.saved(id,"").manifest.getInt("revision")==2;
            store.forget(id);
            assert !store.subscriptions()&&!new ShareStore(base).saved(id,"").dirty();
        }else if(args[0].equals("stop")){
            fail(()->store.check(id,false,null));
            assert store.get(id).getBoolean("stopped");
            assert !store.saved(id,"").dirty();
        }else throw new AssertionError();
        System.out.println("PASS JVM share "+args[0]);
    }
}

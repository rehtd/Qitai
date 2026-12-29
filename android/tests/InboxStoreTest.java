package cn.qitai.hub;

import java.io.*;
import java.security.MessageDigest;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import org.json.JSONObject;
import org.json.JSONArray;

public final class InboxStoreTest {
    interface Failing {void run() throws Exception;}
    private static void reject(Failing test) throws Exception {
        try{test.run();throw new AssertionError("invalid value accepted");}
        catch(Exception expected){}
    }

    public static void main(String[] args) throws Exception {
        File root=new File(args[0]);
        String id="12345678123456781234567812345678";
        InboxStore local=new InboxStore(root,"private-pairing");
        InboxStore other=new InboxStore(root,"another-device");
        String[] invalid={"http://example.com","https://example.com/path","https://a@evil.test",
                "https://example.com?token=x","https://example.com#x","https://example.com:65536",
                "https://example.com/%2f","https://example.com:0","file:///a","javascript:alert(1)"};
        for(String url:invalid)reject(()->InboxStore.relay(url));
        assert InboxStore.relay("https://relay.test:8000/").toString().equals("https://relay.test:8000");
        JSONObject settings=new JSONObject().put("quiet",true).put("quietStart","22:00").put("quietEnd","08:00");
        assert InboxStore.quiet(settings,0);
        assert InboxStore.quiet(settings,22*60);
        assert !InboxStore.quiet(settings,8*60);
        assert !InboxStore.quiet(settings,12*60);
        JSONObject row=new JSONObject().put("id",id).put("read",false).put("saved",false)
                .put("notify",true).put("notifyAt",200).put("title","提醒");
        JSONObject reply=new JSONObject().put("settings",settings).put("items",new JSONArray().put(row));
        assert local.refresh(reply,new JSONObject(),500);
        assert !local.refresh(reply,new JSONObject(),510);
        assert local.snapshot().getInt("unread")==1;
        assert other.snapshot().getJSONArray("items").length()==0;
        local.mark(id,"saved","1");
        local.mark(id,"read","1");
        JSONObject queued=local.pending();
        InboxStore restored=new InboxStore(root,"private-pairing");
        assert restored.snapshot().getInt("pending")==1;
        assert restored.snapshot().getInt("unread")==0;
        assert restored.snapshot().getJSONArray("items").getJSONObject(0).getBoolean("saved");
        reject(()->restored.mark(id,"content","1"));
        reject(()->restored.mark(id,"read","yes"));
        reject(()->restored.mark("../../file","read","1"));
        reject(()->restored.mark(id,"snoozeUntil","-5"));
        reject(()->restored.refresh(new JSONObject(),queued,511));
        assert restored.pending().length()==1;
        // New tap while syncing must not disappear.
        restored.mark(id,"read","0");
        restored.refresh(reply,queued,520);
        assert !restored.pending().getJSONObject(id).getBoolean("read");
        restored.refresh(reply,restored.pending(),530);
        assert restored.pending().length()==0;

        AtomicInteger count=new AtomicInteger();
        InboxStore.Notify notify=(item,hide)->{assert hide;count.incrementAndGet();};
        restored.remind(reply,201,250,720,notify);
        restored.remind(reply,199,250,20,notify);
        assert count.get()==0;
        restored.remind(reply,199,250,720,notify);
        restored.remind(reply,199,250,720,notify);
        assert count.get()==1;
        row.put("notifyAt",300).put("snoozeUntil",300);
        restored.remind(reply,199,299,720,notify);
        assert count.get()==1;
        restored.remind(reply,199,300,720,notify);
        assert count.get()==2;

        // Sync immediately after publishing, with a slow and then a fast phone.
        row.put("notifyAt",401).put("snoozeUntil",0);
        restored.remindSynced(reply,389,391,401,720,notify);
        assert count.get()==3;
        restored.remindSynced(reply,389,391,401,720,notify);
        assert count.get()==3;
        row.put("notifyAt",420);
        restored.remindSynced(reply,429,430,420,720,notify);
        assert count.get()==4;
        row.put("notifyAt",440).put("snoozeUntil",440);
        restored.remindSynced(reply,429,441,435,720,notify);
        assert count.get()==4;
        restored.remindSynced(reply,429,446,440,720,notify);
        assert count.get()==5;
        row.put("notifyAt",450).put("snoozeUntil",0);
        restored.remindSynced(reply,498,499,520,720,notify);
        assert count.get()==5;

        byte[] blob="example".getBytes("UTF-8");
        String hash=InboxStore.hex(MessageDigest.getInstance("SHA-256").digest(blob));
        JSONObject meta=new JSONObject().put("mime","application/pdf").put("size",blob.length).put("sha256",hash);
        row.put("attachments",new JSONArray().put(meta));
        Map<String,InboxStore.Attachment> wanted=local.attachments(reply);
        local.index(wanted);
        InboxStore.Attachment file=wanted.get(hash);
        assert !file.present();
        reject(()->file.write(new ByteArrayInputStream(new byte[blob.length])));
        reject(()->file.write(new ByteArrayInputStream(new byte[blob.length+1])));
        assert local.find(hash)==null;
        file.write(new ByteArrayInputStream(blob));
        assert local.find(hash).present();
        assert other.find(hash)==null;
        assert local.find("../"+hash)==null;
        OfflineStore.Response part=OfflineStore.streamResponse(file.file,file.mime,file.size,"bytes=2-4");
        try(InputStream in=part.body){
            assert part.status==206;
            assert in.read()=='a' && in.read()=='m' && in.read()=='p' && in.read()==-1;
        }
        assert OfflineStore.streamResponse(file.file,file.mime,file.size,"bytes=7-").status==416;
        meta.put("mime","text/html");
        assert local.attachments(reply).isEmpty();
        meta.put("mime","image/png").put("size",InboxStore.FILE_LIMIT+1);
        assert local.attachments(reply).isEmpty();
        local.prune(local.attachments(reply));
        assert local.find(hash)==null;
        System.out.println("Inbox replay, notification rules, endpoint isolation and media checks passed.");
    }
}

package cn.qitai.hub;

import android.app.AlertDialog;
import android.content.*;
import android.graphics.*;
import android.net.Uri;
import android.os.*;
import android.text.InputFilter;
import android.text.InputType;
import android.view.*;
import android.widget.*;
import org.json.*;
import java.io.*;
import java.util.*;
import java.util.concurrent.Future;

/** Receives text only. External intents may fill the address, never approve a connection or choose a file. */
public final class ReceivedActivity extends Screen {
    private LinearLayout form;
    private Runnable back;
    private TextView status;
    private boolean onShelf;
    private boolean suggested;
    private boolean resumed;
    private final List<View> buttons=new ArrayList<>();
    private Future<?> pending;
    private int sequence;
    private String exportId,exportCopy;
    private int exportIndex;
    private interface Task<T>{T execute(ShareStore store) throws Exception;}
    private interface Result<T>{void accept(T value) throws Exception;}

    @Override protected void onCreate(Bundle state){
        super.onCreate(state);initLayout();
        Intent intent=getIntent();
        String input="";
        if(Intent.ACTION_SEND.equals(intent.getAction())){
            try{
                CharSequence text=intent.getCharSequenceExtra(Intent.EXTRA_TEXT);
                input=ShareProtocol.extract(text);
                suggested=intent.getBooleanExtra("offer",false)&&!input.isEmpty();
            }catch(RuntimeException invalid){input="";}
            setIntent(new Intent());
            receive(input);
        }else if("share.paste".equals(intent.getAction())){
            receive("");
        }else if(intent.getAction()!=null&&intent.getAction().matches("share\\.update\\.[0-9a-f]{16}")){
            String id=intent.getAction().substring("share.update.".length());
            screen("我收到的",this::finish);
            button("全部收藏",false,this::home);
            refresh(id);
        }else home();
    }
    private void screen(String title,Runnable previous){
        onShelf=false;
        clear();buttons.clear();back=previous;
        root.setBackgroundColor(BG);
        LinearLayout header=new LinearLayout(this);
        header.setGravity(Gravity.CENTER_VERTICAL);header.setBackgroundColor(Color.WHITE);
        TextView close=label("  ‹ 返回  ",16,TEAL);
        close.setPadding(dp(8),0,dp(8),0);close.setOnClickListener(v->onBackPressed());
        header.addView(close,new LinearLayout.LayoutParams(-2,dp(52)));
        TextView heading=label(title,18,INK);
        heading.setTypeface(Typeface.DEFAULT_BOLD);heading.setSingleLine();heading.setEllipsize(android.text.TextUtils.TruncateAt.END);
        header.addView(heading,new LinearLayout.LayoutParams(0,dp(52),1));
        root.addView(header);
        status=label("",14,TEAL);
        status.setPadding(dp(19),dp(9),dp(19),dp(9));status.setVisibility(View.GONE);
        root.addView(status);
        ScrollView scroll=new ScrollView(this);
        scroll.setFillViewport(true);
        LinearLayout area=new LinearLayout(this);
        area.setOrientation(LinearLayout.VERTICAL);area.setGravity(Gravity.CENTER_HORIZONTAL);
        area.setPadding(dp(18),dp(6),dp(18),dp(36));
        form=new LinearLayout(this);form.setOrientation(LinearLayout.VERTICAL);
        area.addView(form,new LinearLayout.LayoutParams(-1,-2));
        final LinearLayout target=form;
        area.addOnLayoutChangeListener((v,l,t,r,b,a,c,d,e)->{
            int width=Math.min(dp(580),r-l-dp(36));
            if(width>0&&target.getLayoutParams().width!=width){
                ViewGroup.LayoutParams params=target.getLayoutParams();params.width=width;target.setLayoutParams(params);
            }
        });
        scroll.addView(area);root.addView(scroll,new LinearLayout.LayoutParams(-1,0,1));
    }
    private void add(View v,int top){
        LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,-2);
        p.topMargin=dp(top);form.addView(v,p);
    }
    private void note(String text){
        if(text!=null&&!text.isEmpty())add(label(text,14,GRAY),10);
    }
    private void title(String text){
        TextView v=label(text,19,INK);v.setTypeface(Typeface.DEFAULT_BOLD);add(v,18);
    }
    private Button button(String text,boolean primary,Runnable fn){
        Button b=action(text,primary);
        b.setAllCaps(false);b.setPadding(dp(12),dp(10),dp(12),dp(10));
        b.setOnClickListener(v->{if(pending==null)fn.run();});buttons.add(b);add(b,11);
        return b;
    }
    private CheckBox toggle(String text,boolean checked){
        CheckBox box=new CheckBox(this);
        box.setText(text);box.setTextColor(INK);box.setChecked(checked);box.setMinHeight(dp(48));add(box,8);
        return box;
    }
    private EditText input(String label,String hint,String value,int type,int limit){
        add(label(label,15,INK),17);
        EditText edit=new EditText(this);
        edit.setTextSize(16);edit.setTextColor(INK);edit.setHintTextColor(GRAY);
        edit.setBackground(box(Color.WHITE,0xffcfddd8,13));edit.setPadding(dp(14),dp(12),dp(14),dp(12));
        edit.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS|type);
        edit.setFilters(new InputFilter[]{new InputFilter.LengthFilter(limit)});
        edit.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        edit.setSaveEnabled(false);edit.setSingleLine(true);edit.setHint(hint);edit.setText(value);add(edit,7);
        return edit;
    }
    private static String size(long value){
        double n=value;int unit=0;
        while(n>=1024&&unit<3){n/=1024;unit++;}
        return (unit==0?String.valueOf(value):String.format(Locale.ROOT,"%.1f",n))+" "+new String[]{"B","KiB","MiB","GiB"}[unit];
    }
    private static String date(long sec){
        return sec==0?"长期有效":new java.text.SimpleDateFormat("yyyy-MM-dd HH:mm",Locale.ROOT).format(new Date(sec*1000));
    }
    private void message(String text,boolean problem){
        status.setText(text);status.setTextColor(problem?0xff923827:TEAL);
        status.setVisibility(text.isEmpty()?View.GONE:View.VISIBLE);
    }
    private void busy(boolean value){
        for(View v:buttons)v.setEnabled(!value);
        if(value)getWindow().addFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        else getWindow().clearFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
    }
    private <T> void work(String label,Task<T> task,Result<T> success){
        if(pending!=null)return;
        final int seq=++sequence;
        busy(true);message(label,false);
        View v=getCurrentFocus();
        if(v!=null)getSystemService(android.view.inputmethod.InputMethodManager.class).hideSoftInputFromWindow(v.getWindowToken(),0);
        pending=ShareStore.WORKER.submit(()->{
            try{
                ShareStore shelf=new ShareStore(getNoBackupFilesDir());
                T value=task.execute(shelf);
                runOnUiThread(()->{
                    if(isDestroyed()||isFinishing()||seq!=sequence)return;
                    pending=null;busy(false);message("",false);
                    try{success.accept(value);}catch(Exception e){message("无法显示分享记录。",true);}
                });
            }catch(Exception e){
                android.util.Log.w("QitaiTransfer","Stopped: "+e.getClass().getSimpleName());
                String reason=e instanceof ShareProtocol.Invalid?e.getMessage():"操作未完成，请检查网络和空间。重新保存可续传，原副本已保留。";
                runOnUiThread(()->{
                    if(isDestroyed()||isFinishing()||seq!=sequence)return;
                    pending=null;busy(false);message(reason,true);
                });
            }
        });
    }
    private void confirm(String text,Runnable ok){
        new AlertDialog.Builder(this).setTitle("请确认").setMessage(text)
                .setNegativeButton("取消",null).setPositiveButton("确认",(d,w)->ok.run()).show();
    }
    private void home(){
        screen("我收到的",this::finish);
        onShelf=true;
        button("接收分享链接",true,()->{
            String link=ShareClipboard.read(this,true);
            suggested=!link.isEmpty();receive(link);
        });
        button("附近直传",false,()->startActivity(new Intent(this,DirectActivity.class)));
        CheckBox clip=toggle("回到栖台时自动识别分享链接",ShareClipboard.enabled(this));
        clip.setOnCheckedChangeListener((v,on)->ShareClipboard.enabled(this,on));
        note("仅在前台识别，确认前不连接分享站。导入项目后可从首页离线打开，无需配对。");
        work("正在读取本机记录…",ShareStore::items,items->{
            root.post(this::offerClipboard);
            if(items.isEmpty()){
                title("还没有收藏");
                note("复制完整链接，或在其他应用中选择「分享 → 栖台 · 接收分享」。");
            }
            for(JSONObject r:items){
                JSONObject m=r.getJSONObject("latest"),c=r.getJSONObject("copies").optJSONObject(r.optString("current"));
                String state=c==null?"已收藏":"本机 v"+c.optInt("revision");
                if(c!=null&&c.optInt("revision")<m.optInt("revision"))state+=" · 有更新";
                if(r.optBoolean("subscribed"))state+=" · 已订阅";
                if(!r.has("link"))state+=" · 仅本机";
                else if(r.optBoolean("stopped"))state+=" · 来源失效";
                String id=r.getString("id");
                button(m.getString("title")+"  ·  v"+m.getInt("revision")+"\n"+state,false,()->refresh(id));
            }
        });
    }
    private void refresh(String id){work("读取中…",s->s.get(id),this::record);}
    private void receive(String prefilled){
        boolean offer=suggested&&!prefilled.isEmpty();
        suggested=false;
        screen(offer?"识别到栖台分享":"接收分享链接",offer?this::finish:this::home);
        if(offer){
            title("要导入并保存这份分享吗？");
            note("分享来源  "+prefilled.substring(0,prefilled.indexOf("/s/")));
        }
        note("请只连接可信来源。确认后将验证链接，可能占用一个访客名额。核对内容后再决定是否保存。");
        EditText url=offer?null:input("完整分享链接或文案","保留井号和后面的内容",prefilled,InputType.TYPE_TEXT_VARIATION_URI,4096);
        EditText pass=input("访问密码 · 可选","不要输入电脑配对码","",InputType.TYPE_TEXT_VARIATION_PASSWORD,64);
        button(offer?"查看分享":"验证链接",true,()->{
            String link=offer?prefilled:ShareProtocol.extract(url.getText()),password=pass.getText().toString();
            if(link.isEmpty()){
                message(!offer&&url.getText().toString().contains("/_qitai/#")
                        ?"这是临时体验链接，请在浏览器打开。如需导入，请向作者索取项目副本链接。"
                        :"请单独复制一条完整的栖台分享链接，保留 # 和后面的内容。",true);
                return;
            }
            work("正在读取并验证签名清单…",s->s.inspect(link,password),p->{
                pass.setText("");review(p);
            });
        });
        if(offer){
            button("暂不导入",false,this::finish);
            button("手动粘贴其他链接",false,()->receive(""));
            CheckBox auto=toggle("回到栖台时自动识别分享链接",ShareClipboard.enabled(this));
            auto.setOnCheckedChangeListener((v,on)->ShareClipboard.enabled(this,on));
        }
        note("普通文件不会自动执行，网页仅在你选择离线打开后运行。");
    }
    private void identity(JSONObject rec) throws Exception {
        JSONObject m=rec.getJSONObject("latest"),p=rec.getJSONObject("policy");
        title(m.getString("title")+" · v"+m.getInt("revision"));
        note(m.getString("author")+" · "+m.optInt("count")+" 个文件 · "+size(m.optLong("size")));
        note(rec.getString("base")+"\n发布指纹 "+ShareProtocol.fingerprint(rec.getString("key")));
        note((p.getBoolean("download")?"可保存":"仅在线")+(p.getBoolean("follow")?" · 跟随发布":" · 固定版本")+" · "+date(p.getLong("expires"))+(p.getLong("expires")>0?" 到期":""));
        note(m.optString("description"));note(m.optString("note"));
        note("使用许可  "+(m.optString("license").isEmpty()?"未注明":m.optString("license")));
    }
    private void review(ShareStore.Preview preview) throws Exception {
        JSONObject r=preview.record;
        screen("核对来源",()->receive(r.optString("link")));
        identity(r);
        button("核对文件清单",false,()->fileNames(preview.manifest));
        boolean can=r.getJSONObject("policy").optBoolean("follow");
        CheckBox opt=can?toggle("订阅新版提醒",r.optBoolean("subscribed")):null;
        if(can)note("允许后台定期检查。通知受系统权限和省电策略影响，更新需手动确认。");
        EditText memo=input("本机备注 · 可选","仅在本机可见",r.optString("remark"),0,140);
        boolean existing=r.getJSONObject("copies").length()>0;
        boolean allowed=r.getJSONObject("policy").getBoolean("download");
        boolean web="web".equals(r.getJSONObject("latest").getString("kind"));
        if(existing){
            note("已有本机副本。请从详情核对更新，不会重复导入或覆盖文件。");
            button("查看已有副本",true,()->refresh(r.optString("id")));
        }else if(allowed){
            note(web?"加入项目库后可直接打开，进度只保存在你的设备。依赖外部服务的功能可能不可用。":"将校验并保存到「我收到的」，不会自动执行。");
            button(web?"导入并保存项目":"导入并保存文件",true,()->{
                boolean on=opt!=null&&opt.isChecked();
                String remark=memo.getText().toString();
                int version=sequence+1;
                work("正在验证并保存…",s->{
                    JSONObject value=s.importCopy(preview,on,remark,progress(version));
                    ShareJob.reschedule(this,s);return value;
                },v->{record(v);toast(web?"已保存到项目首页":"已保存到我收到的");if(on)permission();});
            });
        }else note("分享者未开放下载，只能收藏链接。");
        button("收藏链接",!allowed&&!existing,()->{
            boolean on=opt!=null&&opt.isChecked();
            String remark=memo.getText().toString();
            work("正在收藏…",s->{
                JSONObject value=s.remember(preview,on,remark);ShareJob.reschedule(this,s);return value;
            },v->{record(v);if(on)permission();});
        });
    }
    private void fileNames(JSONObject manifest){
        JSONArray files=manifest.optJSONArray("files");
        String[] names=new String[files.length()];
        for(int i=0;i<files.length();i++)names[i]=files.optJSONObject(i).optString("path");
        new AlertDialog.Builder(this).setTitle("文件清单").setItems(names,null).setNegativeButton("关闭",null).show();
    }
    private void permission(){
        if(Build.VERSION.SDK_INT>=33&&checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)!=
                android.content.pm.PackageManager.PERMISSION_GRANTED)
            requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS},73);
        else if(!ShareJob.allowed(this))toast("请在系统设置中允许栖台发送分享提醒。");
    }
    private void record(JSONObject r) throws Exception {
        String id=r.getString("id"),copy=r.optString("current","");
        JSONObject m=r.getJSONObject("latest"),p=r.getJSONObject("policy"),copies=r.getJSONObject("copies");
        JSONObject current=copies.optJSONObject(copy);
        boolean online=!r.optBoolean("stopped");
        boolean subscribed=r.optBoolean("subscribed");
        screen("分享详情",this::home);
        identity(r);
        ShareJob.clear(this,id);
        note(r.optString("remark"));note(r.optString("error"));
        if(current!=null){
            title("本机副本 v"+current.getInt("revision"));
            note("上次下载 "+current.optInt("downloads")+" 个文件 · "+size(current.optLong("bytes")));
            if("web".equals(m.optString("kind"))){
                button("离线打开",true,()->open(id,copy,-1));
            }else button("文件与导出",false,()->work("校验副本…",s->s.saved(id,copy),v->browse(id,copy,v)));
        }
        if(online){
            if(p.getBoolean("download"))button(current==null?"保存副本":"查看更新",current==null,
                    ()->work("正在比对版本…",s->s.diff(id),this::compare));
            if(current==null||!p.getBoolean("download"))button("检查更新",false,()->work("连接分享站…",s->{
                try{s.check(id,false,(k,v)->true);}catch(ShareProtocol.Gone stopped){ShareJob.reschedule(this,s);}
                return s.get(id);
            },v->{record(v);if(!v.optBoolean("stopped"))toast("已检查最新发布");}));
            if(p.getBoolean("follow"))button(subscribed?"取消订阅":"订阅更新",false,()->{
                work("更新订阅…",s->{
                    JSONObject next=s.edit(id,r.optString("remark"),!subscribed);
                    ShareJob.reschedule(this,s);return next;
                },v->{record(v);if(!subscribed)permission();});
            });
            button("浏览器查看原链接",false,()->external(Uri.parse(r.optString("link"))));
        }
        if(current!=null && "web".equals(m.optString("kind"))){
            button("附近直传此副本",false,()->startActivity(new Intent(this,DirectActivity.class).putExtra("imported",id)));
            button("文件与导出",false,()->work("校验副本…",s->s.saved(id,copy),v->browse(id,copy,v)));
        }
        if(copies.length()>0)button("管理本机版本",false,()->versions(id,copies,copy));
        note("上次检查  "+date(r.optLong("checked")));
        if(subscribed&&!ShareJob.allowed(this))button("开启系统通知",false,this::permission);
        button("编辑本机备注",false,()->{
            EditText edit=inputDialog(r.optString("remark"));
            new AlertDialog.Builder(this).setTitle("本机备注").setView(edit)
                    .setNegativeButton("取消",null).setPositiveButton("保存",(d,w)->{
                        String memo=edit.getText().toString();
                        work("保存中…",s->s.edit(id,memo,subscribed),this::record);
                    }).show();
        });
        if(r.has("link")||copies.length()==0)button("移除收藏",false,()->confirm("移除链接、访问凭据和订阅，已保存的独立副本会保留。",()->{
            work("移除中…",s->{JSONObject next=s.forget(id);ShareJob.reschedule(this,s);return next;},v->home());
        }));
    }
    private EditText inputDialog(String value){
        EditText edit=new EditText(this);
        edit.setSingleLine();edit.setFilters(new InputFilter[]{new InputFilter.LengthFilter(140)});
        edit.setText(value);return edit;
    }

    private void changes(String heading,List<String> paths){
        if(paths.isEmpty())return;
        button(heading+" · "+paths.size(),false,()->new AlertDialog.Builder(this).setTitle(heading)
                .setItems(paths.toArray(new String[0]),null).setNegativeButton("关闭",null).show());
    }
    private ShareStore.Progress progress(int version){
        return new ShareStore.Progress(){
            public void update(int done,int count,long received){
                runOnUiThread(()->{
                    if(sequence==version&&pending!=null)message("保存中 "+done+" / "+count+" · 下载 "+size(received),false);
                });
            }
            public void retry(int index,int attempt,String reason){
                android.util.Log.i("QitaiTransfer","Retry "+attempt+" "+reason);
                runOnUiThread(()->{
                    if(sequence==version&&pending!=null)message("网络暂时中断，正在续传第 "+(index+1)+" 项 · "+attempt+"/"+ShareProtocol.RETRIES,false);
                });
            }
        };
    }
    private void compare(ShareStore.Plan plan) throws Exception {
        String id=plan.rec.getString("id"),hash=plan.remote.getString("hash");
        JSONObject m=plan.rec.getJSONObject("latest");
        screen("确认版本",()->refresh(id));
        title(m.getString("title")+" · v"+m.getInt("revision"));
        note(m.optString("note"));
        if(plan.sameVersion()){
            note("已是当前版本，所有文件校验通过。");button("返回详情",true,()->refresh(id));return;
        }
        if(plan.dirty()){
            note("本机文件有变化。另存为独立副本，保留原文件。");
            changes("本机改动",plan.old.changed);
        }
        note("预计下载 "+size(plan.bytes)+" · 新副本占用 "+size(m.getLong("size")));
        changes("新增文件",plan.added);
        changes("改动文件",plan.changed);
        changes("移除文件",plan.removed);
        note("先校验文件再切换版本，旧版会保留。请自行核对来源和使用许可，保存不会自动运行。");
        button(plan.dirty()?"另存新副本":plan.old==null?"确认保存":"确认更新",true,()->{
            int version=sequence+1;
            work("开始保存…",s->s.save(id,hash,plan.dirty(),progress(version)),this::record);
        });
    }
    private void versions(String id,JSONObject copies,String current){
        screen("本机版本",()->refresh(id));
        List<String> ids=new ArrayList<>();
        for(Iterator<String> it=copies.keys();it.hasNext();)ids.add(it.next());
        Collections.sort(ids,(a,b)->Integer.compare(copies.optJSONObject(b).optInt("revision"),copies.optJSONObject(a).optInt("revision")));
        for(String copy:ids){
            JSONObject version=copies.optJSONObject(copy);
            String rev="v"+version.optInt("revision");
            title(rev+(copy.equals(current)?" · 当前版本":""));
            note(date(version.optLong("created"))+" · "+size(version.optLong("size")));
            if(!copy.equals(current))button("切换到 "+rev,false,()->work("校验版本…",s->s.restore(id,copy),this::record));
            button("移除 "+rev+" 本机副本",false,()->confirm("只移除选中的本机副本。已导出的文件不受影响。如链接失效，将无法重新下载。",()->
                    work("正在移除…",s->s.removeCopy(id,copy),this::record)));
        }
    }
    private void open(String id,String copy,int index){
        startActivity(new Intent(this,SharedProjectActivity.class)
                .putExtra("record",id).putExtra("copy",copy).putExtra("asset",index));
    }
    private void browse(String id,String copy,ShareStore.Saved saved) throws Exception {
        ShareProtocol.require(saved!=null&&!saved.dirty(),"本机副本校验失败。");
        screen("文件与导出",()->refresh(id));
        note("可预览文本、图片、音视频和 PDF。点击单个文件可另存至系统选择的位置。");
        JSONArray files=saved.manifest.getJSONArray("files");
        ListView list=new ListView(this);
        String[] labels=new String[files.length()];
        for(int i=0;i<files.length();i++){
            JSONObject row=files.getJSONObject(i);
            labels[i]=row.getString("path")+"  ·  "+size(row.getLong("size"));
        }
        list.setAdapter(new ArrayAdapter<>(this,android.R.layout.simple_list_item_1,labels));
        list.setOnItemClickListener((parent,item,i,key)->{
            if(pending!=null)return;
            JSONObject row=files.optJSONObject(i);
            String path=row.optString("path");
            AlertDialog.Builder menu=new AlertDialog.Builder(this).setTitle(path)
                    .setNegativeButton("取消",null)
                    .setPositiveButton("导出文件",(d,w)->export(id,copy,i,path));
            if(!SharedProjectActivity.passive(path).isEmpty())
                menu.setNeutralButton("预览",(d,w)->open(id,copy,i));
            menu.show();
        });
        // Keep the ListView outside the ScrollView, so thousands of files can scroll lazily.
        root.addView(list,new LinearLayout.LayoutParams(-1,0,5));
    }
    private void export(String id,String copy,int i,String path){
        Intent save=new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                .setType("application/octet-stream").putExtra(Intent.EXTRA_TITLE,path.substring(path.lastIndexOf('/')+1));
        exportId=id;exportCopy=copy;exportIndex=i;
        try{startActivityForResult(save,81);}
        catch(ActivityNotFoundException e){toast("找不到系统文件选择器。");}
    }
    @Override protected void onActivityResult(int code,int result,Intent data){
        super.onActivityResult(code,result,data);
        if(code!=81||result!=RESULT_OK||data==null||exportId==null)return;
        Uri uri=data.getData();
        if(uri==null||!"content".equals(uri.getScheme()))return;
        String id=exportId,copy=exportCopy;
        int index=exportIndex;
        exportId=null;
        work("正在校验并导出…",s->{
            ShareStore.Saved saved=s.saved(id,copy);
            ShareProtocol.valid(saved!=null&&!saved.dirty());
            JSONObject row=saved.manifest.getJSONArray("files").getJSONObject(index);
            try(InputStream in=new FileInputStream(ShareStore.file(saved.directory,row));
                OutputStream out=getContentResolver().openOutputStream(uri,"w")){
                ShareProtocol.valid(out!=null);
                byte[] buffer=new byte[ShareProtocol.BUFFER];
                for(int n;(n=in.read(buffer))!=-1;){ShareProtocol.running();out.write(buffer,0,n);}
            }
            return true;
        },ok->message("文件已导出",false));
    }
    @Override protected void onResume(){
        super.onResume();resumed=true;
        root.post(this::offerClipboard);
    }
    @Override protected void onPause(){resumed=false;super.onPause();}
    @Override public void onWindowFocusChanged(boolean focused){
        super.onWindowFocusChanged(focused);
        if(focused&&root!=null)root.post(this::offerClipboard);
    }
    private void offerClipboard(){
        if(!resumed||!onShelf||pending!=null)return;
        String link=ShareClipboard.read(this,false);
        if(!link.isEmpty()){suggested=true;receive(link);}
    }
    @Override public void onBackPressed(){
        if(pending!=null){
            pending.cancel(true);pending=null;++sequence;busy(false);
            message("已请求停止。重新进入详情可核对最终状态。",false);
        }else if(back!=null)back.run();else finish();
    }
    @Override protected void onDestroy(){
        ++sequence;
        if(pending!=null)pending.cancel(true);
        super.onDestroy();
    }
}

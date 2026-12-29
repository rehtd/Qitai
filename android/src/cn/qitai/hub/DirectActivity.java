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
import java.util.zip.*;
import java.nio.charset.StandardCharsets;
import android.webkit.*;
import static cn.qitai.hub.ShareProtocol.require;

/** The activity owns the temporary endpoint. No background listener survives closing it. */
public final class DirectActivity extends Screen {
    private LinearLayout form;
    private Runnable back;
    private TextView status;
    private final List<View> buttons=new ArrayList<>();
    private Future<?> pending;
    private DirectServer server;
    private DirectOffer draft;
    private DirectSources.Selection source,active;
    private boolean fromProject;
    private Nearby.Lan network;
    private int generation;
    private final Handler timer=new Handler(Looper.getMainLooper());
    private static final int FILES=51,TREE=52,PAGE=53,DOCUMENTS=54;
    private interface Task<T>{ T run() throws Exception; }
    private interface Result<T>{ void show(T value) throws Exception; }
    @Override protected void onCreate(Bundle state){
        super.onCreate(state);initLayout();
        File base=getCacheDir();
        ShareStore.WORKER.execute(()->DirectOffer.cleanup(base));
        home();
    }
    private void screen(String title,Runnable previous){
        timer.removeCallbacksAndMessages(null);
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
    private void busy(boolean value){for(View v:buttons)v.setEnabled(!value);}
    private <T> void work(String text,Task<T> job,Result<T> done){
        if(pending!=null)return;
        int turn=++generation;
        message(text,false);busy(true);
        View focused=getCurrentFocus();
        if(focused!=null)getSystemService(android.view.inputmethod.InputMethodManager.class)
                .hideSoftInputFromWindow(focused.getWindowToken(),0);
        pending=ShareStore.WORKER.submit(()->{
            try{
                T value=job.run();
                runOnUiThread(()->{
                    if(isFinishing()||isDestroyed()||turn!=generation){
                        if(value instanceof Closeable)try{((Closeable)value).close();}catch(Exception ignored){}
                        return;
                    }
                    pending=null;busy(false);message("",false);
                    try{done.show(value);}catch(Exception e){message("无法显示所选内容。",true);}
                });
            }catch(Exception e){
                String error=e instanceof ShareProtocol.Invalid?e.getMessage():"操作未完成，请检查所选文件、权限、存储空间和网络。";
                runOnUiThread(()->{
                    if(isFinishing()||isDestroyed()||turn!=generation)return;
                    pending=null;busy(false);message(error,true);
                });
            }
        });
    }
    private void discard(){
        if(draft!=null){DirectOffer old=draft;draft=null;ShareStore.WORKER.execute(old::close);}
    }
    private void home(){
        discard();source=null;active=null;fromProject=false;
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        screen("附近直传",this::finish);
        title("把项目分享给朋友");
        note("连接同一 Wi-Fi，或让另一台设备加入你的热点。无需电脑、账号或配对。");
        work("正在检查网络…",Nearby::networks,items->{
            if(items.isEmpty()){
                note("未找到局域网 IPv4 地址。请连接 Wi-Fi 或开启热点，再重新检测。");
            }else{
                network=items.get(0);
                if(items.size()>1){
                    Button choose=button("网络  "+network,false,()->{});
                    choose.setOnClickListener(v->{
                        String[] options=new String[items.size()];
                        for(int i=0;i<items.size();i++)options[i]=items.get(i).toString();
                        new AlertDialog.Builder(this).setTitle("选择发送和发现使用的网络").setItems(options,(d,i)->{
                            network=items.get(i);choose.setText("网络  "+network);
                        }).show();
                    });
                }else note("当前网络  "+network);
                String offline=getIntent().getStringExtra("offline");
                String imported=getIntent().getStringExtra("imported");
                getIntent().removeExtra("offline");getIntent().removeExtra("imported");
                if(offline!=null && offline.matches("[a-f0-9]{16}") || imported!=null && imported.matches("[a-f0-9]{16}")){
                    try{
                        DirectSources.Selection chosen=offline!=null?
                            DirectSources.offline(OfflineSync.get(this).store,offline):DirectSources.saved(getNoBackupFilesDir(),imported);
                        fromProject=true;
                        button("分享选中项目",true,()->prepare(chosen));
                        if(items.size()==1)prepare(chosen);
                    }catch(IOException unavailable){note("无法读取这个项目，请重新选择。");}
                }else button("分享项目",true,this::choose);
                button("查找附近",false,this::scan);
            }
            button("粘贴完整链接",false,()->startActivity(new Intent(this,ReceivedActivity.class).setAction("share.paste")));
            button("重新检测网络",false,this::home);
            note("只在可信网络中使用。局域网传输为明文，取件码和访问密码不提供传输加密。");
        });
    }
    private void scan(){
        screen("查找附近",this::home);
        button("再次查找",false,this::scan);
        work("正在查找同一网络的发送端…",()->Nearby.scan(network),peers->{
            if(peers.isEmpty()){
                title("没有发现发送端");
                note("确认对方已开启「附近可见」。若路由器屏蔽广播，请改用完整分享链接。访客网络隔离时需更换网络。");
                button("粘贴完整链接",true,()->startActivity(new Intent(this,ReceivedActivity.class).setAction("share.paste")));
            }else{
                note("核对发送端的地址和尾号，再选择设备。");
                for(Nearby.Peer peer:peers)button(peer.label(),true,()->accept(peer));
            }
        });
    }
    private void accept(Nearby.Peer peer){
        screen("核对发送端",this::scan);title(peer.label());
        EditText pin=input("8 位取件码","请查看对方屏幕","",0,8);
        pin.setInputType(InputType.TYPE_CLASS_NUMBER);
        button("获取链接",true,()->{
            String code=pin.getText().toString();
            if(!code.matches("[0-9]{8}")){message("请输入 8 位数字。",true);return;}
            work("正在获取分享链接…",()->ShareProtocol.nearby(peer.base,peer.work,code),link->{
                startActivity(new Intent(this,ReceivedActivity.class).setAction(Intent.ACTION_SEND)
                        .putExtra(Intent.EXTRA_TEXT,link).putExtra("offer",true));finish();
            });
        });
        note("取件码只用于获取链接。若对方设置了访问密码，下一步再输入。");
    }
    private void choose(){
        discard();
        screen("选择要分享的项目",this::home);
        note("朋友可导入自己的栖台直接使用。只复制项目资源，不包含你的网页进度、配对和后台服务。");
        work("正在查找本机副本…",()->{
            LinkedHashMap<String,DirectSources.Selection> list=new LinkedHashMap<>();
            if(!BuildInfo.UNIVERSAL||!HubApi.prefs(this).getString("serverKey","").isEmpty()){
                OfflineStore store=OfflineSync.get(this).store;
                JSONArray items=store.list();
                for(int i=0;i<items.length();i++){
                    JSONObject m=items.getJSONObject(i);
                    if(m.optBoolean("project"))list.put("已下载 · "+m.getString("name")+"  #"+(i+1),DirectSources.offline(store,m.getString("id")));
                }
            }
            int at=0;
            for(JSONObject item:new ShareStore(getNoBackupFilesDir()).items()){
                JSONObject m=item.getJSONObject("copies").optJSONObject(item.optString("current"));
                if(m!=null && "web".equals(item.getJSONObject("latest").optString("kind")))
                    list.put("已保存 · "+m.getString("title")+"  #"+(++at),
                        DirectSources.saved(getNoBackupFilesDir(),item.getString("id")));
            }
            return list;
        },items->{
            if(!items.isEmpty())title("本机项目与副本");
            for(String label:items.keySet())button(label,false,()->prepare(items.get(label)));
            if(items.isEmpty())note("暂时没有已下载或已导入的项目。可以先从电脑下载，或选择本机网页项目文件夹。");
            button("选择项目文件夹",items.isEmpty(),()->pick(TREE));
            button("选择单页 HTML 项目",false,()->pick(PAGE));
            note("目录内有多个首页时可以选择。单页项目应自带样式和脚本，需要其他资源时请选择整个目录。");
            button("其他 · 发送普通文件",false,()->pick(FILES));
            button("其他 · 发送文件夹",false,()->pick(DOCUMENTS));
        });
    }
    private void pick(int code){
        Intent intent=new Intent(code==TREE||code==DOCUMENTS?Intent.ACTION_OPEN_DOCUMENT_TREE:Intent.ACTION_OPEN_DOCUMENT);
        if(code==PAGE)intent.addCategory(Intent.CATEGORY_OPENABLE).setType("*/*");
        if(code==FILES)intent.addCategory(Intent.CATEGORY_OPENABLE).setType("*/*").putExtra(Intent.EXTRA_ALLOW_MULTIPLE,true);
        try{startActivityForResult(intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION),code);}
        catch(ActivityNotFoundException e){message("此设备没有可用的文件选择器。",true);}
    }
    @Override protected void onActivityResult(int code,int result,Intent data){
        super.onActivityResult(code,result,data);
        if(result!=RESULT_OK||data==null)return;
        if((code==TREE||code==DOCUMENTS)&&data.getData()!=null)
            prepare(DirectSources.tree(getContentResolver(),data.getData(),code==TREE));
        if(code==PAGE&&data.getData()!=null)
            prepare(DirectSources.files(getContentResolver(),Collections.singletonList(data.getData()),true));
        if(code==FILES){
            ArrayList<Uri> list=new ArrayList<>();
            ClipData clip=data.getClipData();
            if(clip!=null)for(int i=0;i<clip.getItemCount();i++)list.add(clip.getItemAt(i).getUri());
            else if(data.getData()!=null)list.add(data.getData());
            prepare(DirectSources.files(getContentResolver(),list,false));
        }
    }
    private void prepare(DirectSources.Selection selection){
        source=selection;
        String previous=server!=null&&server.offer.web?server.offer.entry:"";
        work("正在准备只读副本并核对文件…",()->{
            DirectOffer o=new DirectOffer(getCacheDir());
            try{
                selection.read(o);
                o.finishSelection(previous);
                require(o.rows.length()>0,"无可分享文件，已过滤隐藏项、配置、密钥和不兼容路径。");
                return o;
            }catch(Exception e){o.close();throw e;}
        },this::review);
    }
    private void review(DirectOffer offer) throws Exception {
        draft=offer;
        boolean update=server!=null;
        screen(update?"核对新版":"核对发送范围",()->{discard();if(update)live();else if(fromProject)finish();else choose();});
        title(offer.title);
        note((offer.projectOnly?"可导入项目库 · ":"普通文件 · ")+offer.rows.length()+" 个资源 · "+size(offer.total));
        if(offer.projectOnly){
            if(!update&&offer.pages.size()>1){
                Button home=button(offer.entry.isEmpty()?"请选择项目首页":"项目首页 · "+offer.entry,false,()->{});
                home.setOnClickListener(v->new AlertDialog.Builder(this).setTitle("选择项目首页")
                        .setItems(offer.pages.toArray(new String[0]),(d,index)->{
                            offer.entry=offer.pages.get(index);home.setText("项目首页 · "+offer.entry);
                        }).show());
            }else note("项目首页 · "+offer.entry);
            if(offer.unsupported>0)note("已排除 "+offer.unsupported+" 个非网页资源，请确认项目可以离线使用。");
        }
        if(offer.skipped>0)note("已过滤 "+offer.skipped+" 项，含隐藏文件、密钥、配置或不兼容路径。请核对清单，网页可能缺少资源。");
        String[] names=new String[offer.rows.length()];
        for(int i=0;i<names.length;i++)names[i]=offer.rows.getJSONObject(i).getString("path");
        button("查看全部文件",false,()->new AlertDialog.Builder(this).setTitle("发送清单").setItems(names,null)
                .setPositiveButton("返回",null).show());
        if(update){
            if(offer.skipped>0&&server.offer.web){note("新版有文件被过滤，请先核对并清理目录再更新。");return;}
            note("发布后将保留原链接、取件码、名额和到期时间。接收端检查更新后可只下载有变化的文件。");
            button("确认发布新版",true,()->{
                DirectServer current=server;
                work("正在签名并切换版本…",()->{
                    offer.web=offer.asWeb()&&current.offer.web;
                    current.replace(offer);return true;
                },ok->{draft=null;live();});
            });
            return;
        }
        EditText name=input("分享名称","请填写名称",offer.title,0,80);
        CheckBox checked=offer.projectOnly&&offer.skipped>0?toggle("已核对过滤项和资源清单，继续分享项目",false):null;
        if(!offer.projectOnly)note("本次按普通文件接收，不加入项目库。");
        CheckBox discover=toggle("附近可见 · 取件码获取链接",true);
        EditText pass=input("访问密码 · 可选","请单独告知接收方","",InputType.TYPE_TEXT_VARIATION_PASSWORD,64);
        String[] choices={"15 分钟","30 分钟","1 小时","4 小时"};
        int[] durations={15,30,60,240},minutes={15},seats={1};
        Button ttl=button("有效期 · 15 分钟",false,()->{});
        ttl.setOnClickListener(v->new AlertDialog.Builder(this).setTitle("有效期").setItems(choices,(d,i)->{
            minutes[0]=durations[i];ttl.setText("有效期 · "+choices[i]);}).show());
        Button count=button("访问名额 · 1",false,()->{});
        count.setOnClickListener(v->new AlertDialog.Builder(this).setTitle("首次验证即占用名额")
                .setItems(new String[]{"1","2","5","10","30","100"},(d,i)->{
                    seats[0]=new int[]{1,2,5,10,30,100}[i];count.setText("访问名额 · "+seats[0]);}).show());
        button("开始直传",true,()->{
            offer.title=name.getText().toString().trim();
            if(offer.title.isEmpty()){message("请填写分享名称。",true);return;}
            if(offer.projectOnly&&!offer.asWeb()){message("请先选择项目首页。",true);return;}
            if(checked!=null&&!checked.isChecked()){message("请先核对过滤项和资源清单。",true);return;}
            offer.web=offer.projectOnly;
            String pwd=pass.getText().toString().trim();
            boolean visible=discover.isChecked();
            work("正在建立临时直传…",()->new DirectServer(network,offer,minutes[0],seats[0],pwd,visible),
                    endpoint->{server=endpoint;draft=null;active=source;live();});
        });
        note("仅分享你有权发布的文件。请检查内容中是否包含个人信息或内嵌密钥。获取链接者可验证、保存并保留副本。");
    }
    private void stop(){
        if(server!=null){server.close();server=null;}
        home();
    }
    private void live(){
        DirectServer s=server;
        if(s==null){home();return;}
        Runnable confirmStop=()->new AlertDialog.Builder(this).setTitle("停止直传并返回？")
                .setMessage("链接会立即失效，正在传输的设备可能中断。对方已保存的副本仍可使用。")
                .setPositiveButton("确认停止",(d,w)->{if(server==s)stop();})
                .setNegativeButton("继续分享",null).show();
        screen("正在直传",confirmStop);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        title(s.offer.title+" · v"+s.offer.revision);
        note(s.host+" · "+s.work.substring(18));
        if(s.visible())title("取件码  "+s.pin);
        else note("附近发现未开启或端口被占用，可用二维码或完整链接接收。");
        TextView stats=label("",15,TEAL);add(stats,10);
        note("请保持本页打开。对方点击「查找附近」，核对地址与尾号后输入取件码。"+
                (s.password.isEmpty()?"":"还需输入访问密码。"));
        button("停止直传",false,confirmStop);
        button("显示二维码",true,()->qr(s));
        button("复制分享链接",false,()->{
            getSystemService(ClipboardManager.class).setPrimaryClip(ClipData.newPlainText("栖台分享",s.link));
            ShareClipboard.read(this,true);toast("已复制完整链接");
        });
        button("发送直传链接",false,()->startActivity(Intent.createChooser(new Intent(Intent.ACTION_SEND)
                .setType("text/plain").putExtra(Intent.EXTRA_TEXT,"【栖台分享】\n"+s.link+"\n请连到同一局域网或热点，复制完整链接后用栖台核对并导入。"),"分享链接")));
        if(s.visible())button("关闭附近发现",false,()->{s.hide();live();});
        button("重新读取并发布新版",false,()->prepare(active));
        note("更新会重新读取原文件或文件夹。检查新版清单后再发布。停止或到期后，完整链接也会失效。");
        timer.post(new Runnable(){public void run(){
            if(isDestroyed()||isFinishing()||server!=s)return;
            if(s.closed){stop();message(s.reason,false);return;}
            long left=Math.max(0,s.expires-DirectServer.now());
            stats.setText(String.format(Locale.ROOT,"剩余 %d:%02d  ·  已访问 %d/%d\n已发送 %s",left/60,left%60,
                    s.visits(),s.slots,size(s.sent.get()))+(s.resumed.get()>0?"  ·  续传跳过 "+size(s.resumed.get()):""));
            timer.postDelayed(this,900);
        }});
    }
    private void qr(DirectServer s){
        try(ZipInputStream zip=new ZipInputStream(getAssets().open("builtin.zip"))){
            for(ZipEntry e;(e=zip.getNextEntry())!=null;){
                if(!e.getName().equals("vendor/qr.js"))continue;
                String script=new String(ShareProtocol.read(zip,262144),StandardCharsets.UTF_8);
                WebView view=new WebView(this);
                WebSettings settings=view.getSettings();
                settings.setAllowFileAccess(false);settings.setAllowContentAccess(false);
                settings.setBlockNetworkLoads(true);settings.setJavaScriptEnabled(true);
                view.loadDataWithBaseURL(null,"<meta name=viewport content='width=device-width'><style>*{margin:0}canvas{width:100%}</style>"+
                        "<canvas id='q'></canvas><script>"+script+"\nwindow.drawQR(document.getElementById('q'),"+
                        JSONObject.quote(s.link)+");</script>","text/html","UTF-8",null);
                FrameLayout box=new FrameLayout(this);box.addView(view,new FrameLayout.LayoutParams(-1,dp(325)));
                box.addOnLayoutChangeListener((v,l,t,r,b,ol,ot,or,ob)->{
                    if(r>l&&b-t!=r-l){ViewGroup.LayoutParams p=view.getLayoutParams();p.height=r-l;view.setLayoutParams(p);}
                });
                AlertDialog dialog=new AlertDialog.Builder(this).setView(box).setPositiveButton("关闭",null).create();
                dialog.setOnDismissListener(d->{box.removeAllViews();view.destroy();});dialog.show();return;
            }
        }catch(Exception ignored){}
        message("二维码不可用，请复制链接。",true);
    }
    @Override public void onBackPressed(){
        if(pending==null){if(back!=null)back.run();else finish();return;}
        message("正在处理，可退出并停止直传。",false);
        new AlertDialog.Builder(this).setTitle("取消并退出直传？").setPositiveButton("退出",(d,w)->finish())
                .setNegativeButton("继续",null).show();
    }
    @Override protected void onDestroy(){
        generation++;timer.removeCallbacksAndMessages(null);
        if(pending!=null)pending.cancel(true);
        if(server!=null)server.close();
        discard();super.onDestroy();
    }
}

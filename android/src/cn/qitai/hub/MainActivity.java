package cn.qitai.hub;

import android.app.AlertDialog;
import android.content.*;
import android.graphics.Color;
import android.graphics.Typeface;
import android.net.Uri;
import android.os.*;
import android.text.*;
import android.view.*;
import android.webkit.*;
import android.widget.*;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import org.json.JSONObject;

public final class MainActivity extends Screen {
    private SharedPreferences prefs;
    private Connections connections;
    private RouteMonitor routes;
    private String renderedBase="";
    private int changing=-1;
    private JSONObject resumeRoute;
    private BundleStore local;
    private OfflineSync downloads;
    private boolean checkingProjects;
    private final Runnable projectPoll=this::checkProjects;
    private final Runnable downloadListener=this::refreshDownloads;
    private final Handler handler=new Handler(Looper.getMainLooper());
    private boolean foreground, ready, later;
    private HubApi watching;
    private int viewId;
    private LinearLayout banner;
    private final Runnable retry=()->watch(false);

    private LinearLayout incoming;
    private int importGeneration;
    private boolean maySuggest;

    private void showReceived(String link,boolean prompt){
        Intent intent=new Intent(this,ReceivedActivity.class);
        if(!link.isEmpty())intent.setAction(Intent.ACTION_SEND).setType("text/plain")
                .putExtra(Intent.EXTRA_TEXT,link).putExtra("offer",true);
        else if(prompt)intent.setAction("share.paste");
        startActivity(intent);
    }
    private void direct(){startActivity(new Intent(this,DirectActivity.class));}
    private void pasteShare(){showReceived(ShareClipboard.read(this,true),true);}
    private void offerShare(){
        if(!foreground||!maySuggest||!hasWindowFocus()||isFinishing()||!pendingMessage.isEmpty())return;
        if(page!=null){
            if(!ready)return;
            int sequence=viewId;
            page.evaluateJavascript("Boolean(window.qitaiCanSuggestImport&&window.qitaiCanSuggestImport())",value->{
                if(viewId==sequence&&"true".equals(value))checkShare();
            });
        }else if(incoming!=null)checkShare();
    }
    private void checkShare(){
        if(!foreground||!maySuggest||!hasWindowFocus()||isFinishing()||!pendingMessage.isEmpty())return;
        maySuggest=false;
        String link=ShareClipboard.read(this,false);
        if(!link.isEmpty())showReceived(link,true);
    }
    @Override public void onWindowFocusChanged(boolean focused){
        super.onWindowFocusChanged(focused);
        if(focused&&root!=null)root.post(this::offerShare);
    }
    private void openImported(String id,String copy){
        startActivity(new Intent(this,SharedProjectActivity.class).putExtra("record",id)
                .putExtra("copy",copy).putExtra("asset",-1));
    }
    private void receivedAction(Uri dest){
        String op=dest.getQueryParameter("op");
        if(op==null){showReceived("",false);return;}
        if("direct".equals(op)){direct();return;}
        if("share".equals(op)){
            String project=dest.getQueryParameter("id");
            if(project!=null && project.matches("[a-f0-9]{16}") && downloads!=null && downloads.installed(project))
                startActivity(new Intent(this,DirectActivity.class).putExtra("offline",project));
            else toast("请先将项目下载到手机。");
            return;
        }
        if("paste".equals(op)){pasteShare();return;}
        String id=dest.getQueryParameter("id"),copy=dest.getQueryParameter("copy");
        if(id==null||copy==null||!id.matches("[a-f0-9]{16}")||!copy.matches("[a-f0-9]{32}"))return;
        if("open".equals(op))openImported(id,copy);
        if("detail".equals(op))startActivity(new Intent(this,ReceivedActivity.class).setAction("share.update."+id));
    }

    /** The phone's independent project library works before pairing and without a server. */
    private String shelfTerm="";
    private void showShelf(org.json.JSONArray rows){
        add(incoming,label("我的项目  ·  "+rows.length()+" 个已导入",16,TEAL),16);
        LinearLayout list=new LinearLayout(this);list.setOrientation(LinearLayout.VERTICAL);
        Runnable render=()->{
            list.removeAllViews();
            for(int i=0;i<rows.length();i++){
                JSONObject item=rows.optJSONObject(i);
                String id=item.optString("id"),title=item.optString("title"),author=item.optString("author");
                if(!(title+" "+author).toLowerCase(Locale.ROOT).contains(shelfTerm))continue;
                LinearLayout row=new LinearLayout(this);
                row.setGravity(Gravity.CENTER_VERTICAL);
                Button open=action("离线打开 "+title+" · v"+item.optInt("revision"),false);
                open.setAllCaps(false);open.setMaxLines(2);open.setEllipsize(TextUtils.TruncateAt.END);
                open.setOnClickListener(v->openImported(id,item.optString("copy")));
                row.addView(open,new LinearLayout.LayoutParams(0,-2,1));
                Button more=action(item.optBoolean("newer")?"更新":"•••",false);
                more.setContentDescription(title+" 的项目管理");
                more.setOnClickListener(v->startActivity(new Intent(this,ReceivedActivity.class)
                        .setAction("share.update."+id)));
                LinearLayout.LayoutParams side=new LinearLayout.LayoutParams(dp(76),-2);
                side.leftMargin=dp(8);row.addView(more,side);
                add(list,row,8);
            }
            if(list.getChildCount()==0)add(list,label("没有找到相符的项目。",14,GRAY),8);
        };
        if(rows.length()>3){
            EditText query=field("查找项目或作者",shelfTerm,false);
            query.addTextChangedListener(new TextWatcher(){
                public void beforeTextChanged(CharSequence s,int start,int count,int after){}
                public void onTextChanged(CharSequence s,int start,int before,int count){}
                public void afterTextChanged(Editable text){shelfTerm=text.toString().trim().toLowerCase(Locale.ROOT);render.run();}
            });
            add(incoming,query,8);
        }else shelfTerm="";
        add(incoming,list,0);render.run();
    }

    private void refreshImports(){
        if(!foreground||incoming==null&&(!ready||page==null))return;
        final int generation=++importGeneration,sequence=viewId;
        ShareStore.WORKER.execute(()->{
            try{
                org.json.JSONArray rows=new ShareStore(getNoBackupFilesDir()).library();
                handler.post(()->{
                    if(!foreground||sequence!=viewId||generation!=importGeneration)return;
                    if(page!=null&&ready){
                        String payload=JSONObject.quote(rows.toString()).replace("\u2028","\\u2028").replace("\u2029","\\u2029");
                        page.evaluateJavascript("window.qitaiImportsChanged && window.qitaiImportsChanged(JSON.parse("+payload+"))",null);
                    }else if(incoming!=null){
                        incoming.removeAllViews();
                        if(rows.length()>0)showShelf(rows);
                    }
                });
            }catch(Exception unavailable){
                // A damaged optional library must not prevent pairing or access to the computer.
                handler.post(()->{if(foreground&&sequence==viewId&&generation==importGeneration)
                    toast("无法读取导入的项目，请检查「我收到的」。");});
            }
        });
    }

    private String pendingMessage="";
    private final Runnable messagePoll=this::checkMessages;
    private final java.util.concurrent.ExecutorService edits=
            java.util.concurrent.Executors.newSingleThreadExecutor();

    private void inboxChanged(int sequence){
        if(sequence!=viewId || page==null || !ready || !foreground)return;
        page.evaluateJavascript("window.qitaiInboxChanged && window.qitaiInboxChanged()",null);
    }

    private void checkMessages(){
        handler.removeCallbacks(messagePoll);
        if(!foreground || !ready || !prefs.contains("token"))return;
        handler.postDelayed(messagePoll,60000);
        if(Messages.running.get()){
            handler.removeCallbacks(messagePoll);
            handler.postDelayed(messagePoll,2500);
            return;
        }
        int sequence=viewId;
        Messages messages=new Messages(this);
        new Thread(()->messages.sync(()->handler.post(()->inboxChanged(sequence))),"qitai-inbox").start();
    }

    private void inbox(Uri dest){
        String operation=dest.getQueryParameter("op");
        if("settings".equals(operation)){messageSettings();return;}
        if("sync".equals(operation)){checkMessages();return;}
        if(!"mark".equals(operation))return;
        int sequence=viewId;
        Messages messages=new Messages(this);
        edits.execute(()->{
            try{
                messages.mark(dest);
                handler.post(()->{
                    inboxChanged(sequence);
                    if(sequence==viewId){
                        handler.removeCallbacks(messagePoll);
                        handler.postDelayed(messagePoll,800);
                    }
                });
            }catch(Exception failed){
                handler.post(()->{if(sequence==viewId)toast("无法保存消息状态，请重试。");});
            }
        });
    }

    private void messageSettings(){
        int sequence=viewId;
        LinearLayout form=new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        form.setPadding(dp(20),dp(10),dp(20),dp(16));
        CheckBox enabled=new CheckBox(this);
        enabled.setText("允许系统通知");
        enabled.setChecked(prefs.contains(Messages.ENABLED) && Messages.permitted(this));
        add(form,enabled,0);
        add(form,label("后台由系统安排，通常每 15 分钟检查一次。省电模式下提醒可能延后。",14,GRAY),4);
        Button settings=action("系统通知设置",false);
        settings.setOnClickListener(v->{
            try{startActivity(new Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                    .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE,getPackageName()));}
            catch(ActivityNotFoundException e){toast("请在系统设置中搜索栖台。");}
        });
        add(form,settings,12);
        String old=prefs.getString(Messages.RELAY,"");
        CheckBox cloud=new CheckBox(this);
        cloud.setText("另接入独立 HTTPS 消息服务");
        cloud.setChecked(!old.isEmpty());
        add(form,cloud,18);
        LinearLayout group=new LinearLayout(this);
        group.setOrientation(LinearLayout.VERTICAL);
        add(group,label("仅填写自己信任的服务。仅接收该服务的消息并回传标记，电脑配对凭证不会上传。",14,GRAY),4);
        EditText host=field("https://example.org",old,false);
        host.setFilters(new InputFilter[]{new InputFilter.LengthFilter(256)});
        add(group,host,10);
        EditText token=field(old.isEmpty()?"云端设备令牌":"地址不变时留空沿用原令牌","",false);
        token.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_PASSWORD);
        token.setFilters(new InputFilter[]{new InputFilter.LengthFilter(256)});
        token.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        add(group,token,8);
        add(form,group,0);
        group.setVisibility(old.isEmpty()?View.GONE:View.VISIBLE);
        cloud.setOnCheckedChangeListener((button,on)->group.setVisibility(on?View.VISIBLE:View.GONE));
        ScrollView scroll=new ScrollView(this);
        scroll.addView(form);
        AlertDialog dialog=new AlertDialog.Builder(this).setTitle("消息与通知").setView(scroll)
                .setPositiveButton("保存",null).setNegativeButton("取消",null).show();
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v->{
            if(sequence!=viewId){dialog.dismiss();return;}
            SharedPreferences.Editor changes=prefs.edit();
            if(cloud.isChecked()){
                try{
                    String url=InboxStore.relay(host.getText().toString()).toASCIIString();
                    String key=token.getText().toString().trim();
                    if(key.isEmpty() && old.equals(url))key=prefs.getString(Messages.SECRET,"");
                    if(key.equals(prefs.getString("token","")))throw new IOException();
                    HubApi.relay(url,key);
                    changes.putString(Messages.RELAY,url).putString(Messages.SECRET,key);
                }catch(Exception invalid){
                    toast("请检查 HTTPS 根地址和独立的云端设备令牌。");
                    return;
                }
            }else changes.remove(Messages.RELAY).remove(Messages.SECRET);
            if(enabled.isChecked()){
                if(!prefs.contains(Messages.ENABLED)){
                    changes.putLong(Messages.ENABLED,System.currentTimeMillis()/1000)
                            .putString(Messages.CLICK,UUID.randomUUID().toString());
                }
            }else{
                changes.remove(Messages.ENABLED).remove(Messages.CLICK);
                getSystemService(android.app.NotificationManager.class).cancelAll();
            }
            changes.apply();
            dialog.dismiss();
            if(enabled.isChecked() && Build.VERSION.SDK_INT>=33 &&
                    checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)!=android.content.pm.PackageManager.PERMISSION_GRANTED)
                requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS},71);
            else if(enabled.isChecked() && !Messages.permitted(this))toast("请在系统设置中允许栖台发送通知。");
            MessageJob.schedule(this);
            inboxChanged(sequence);
            checkMessages();
        });
    }

    @Override public void onRequestPermissionsResult(int code,String[] permissions,int[] results){
        super.onRequestPermissionsResult(code,permissions,results);
        if(code==71){
            if(!Messages.permitted(this))toast("尚未允许通知，仍可在收件箱查看消息。");
            MessageJob.schedule(this);
            inboxChanged(viewId);
        }
    }

    @Override protected void onCreate(Bundle saved){
        super.onCreate(saved);
        initLayout();
        Feedback.record(this,"launch");
        Feedback.record(this,"return");
        prefs=HubApi.prefs(this);
        if(MoveClient.welcome(this,prefs))return;
        connections=new Connections(this,this::openLibrary,()->setup(null));
        routes=new RouteMonitor(this,handler,prefs,new RouteMonitor.Listener(){
            public void selected(String address){routeSelected(address);}
            public void changed(){disconnectWatcher();ProjectRoutes.networkChanged();}
        });
        try {
            local=HubApi.store(this);
            if(local.pending()!=0) local.activate();
        }catch(IOException ex){
            if(local==null){
                root.addView(label("本地资源不可用，请重新安装栖台。",16,TEAL));
                feedbackActions(root);
                return;
            }
            toast("新资源未能启用，已保留当前版本。");
        }
        if(!BuildInfo.UNIVERSAL || prefs.contains("serverKey"))loadDownloads();
        UpdateJob.schedule(this);
        MessageJob.schedule(this);
        ShareJob.schedule(this);
        if(saved==null)pendingMessage=Messages.messageId(getIntent(),prefs);
        Uri deep=getIntent().getData();
        if(deep!=null || !prefs.contains("token")) setup(deep);
        else openLibrary();
    }
    private void loadDownloads(){
        if(downloads!=null)return;
        try {
            downloads=OfflineSync.get(this);
            downloads.listen(downloadListener);
        }catch(IOException error){toast("离线目录暂时不可用，仍可在线使用。");}
    }
    @Override protected void onNewIntent(Intent intent){
        super.onNewIntent(intent);
        if(routes==null)return;
        if(intent.getData()!=null){setup(intent.getData());return;}
        String id=Messages.messageId(intent,prefs);
        if(id.isEmpty() || !prefs.contains("token"))return;
        pendingMessage=id;
        if(page==null || !ready || !renderedBase.equals(prefs.getString("base",""))){
            openLibrary();
        }else{
            int sequence=viewId;
            page.evaluateJavascript("window.qitaiOpenMessage && window.qitaiOpenMessage("+JSONObject.quote(id)+")",v->{
                if(sequence==viewId && id.equals(pendingMessage))pendingMessage="";
            });
            routes.request();
        }
    }

    private void add(LinearLayout form,View view,int top){
        LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(-1,-2);
        p.topMargin=dp(top);
        form.addView(view,p);
    }
    private void feedbackActions(LinearLayout form){
        LinearLayout row=new LinearLayout(this);
        Button link=action("意见反馈",false), stats=action("匿名统计",false);
        link.setOnClickListener(v->Feedback.open(this));
        stats.setOnClickListener(v->Feedback.settings(this));
        row.addView(link,new LinearLayout.LayoutParams(0,-2,1));
        LinearLayout.LayoutParams right=new LinearLayout.LayoutParams(0,-2,1);
        right.setMarginStart(dp(8));
        row.addView(stats,right);
        add(form,row,12);
    }
    private EditText field(String hint,String value,boolean numeric){
        EditText view=new EditText(this);
        view.setSingleLine();view.setTextSize(17);view.setTextColor(INK);view.setHintTextColor(0xff82928f);
        view.setHint(hint);view.setText(value);view.setBackground(box(Color.WHITE,0xffd8e3df,13));
        view.setPadding(dp(15),dp(13),dp(15),dp(13));
        view.setInputType(numeric?InputType.TYPE_CLASS_NUMBER:InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_VARIATION_URI);
        view.setFilters(new InputFilter[]{new InputFilter.LengthFilter(numeric?8:64)});
        return view;
    }
    private void setup(Uri deep){ setup(deep,null); }

    private void setup(Uri deep,String retryAddress){
        routes.pause();
        resumeRoute=null;
        connections.reset();
        disconnectWatcher();
        final int sequence=++viewId;
        ready=false;clear();
        String address=prefs.getString("base","").replace("http://","");
        String incoming=null;
        String pairScheme=BuildInfo.UNIVERSAL?"qitai-universal":"qitai";
        if(deep!=null && pairScheme.equals(deep.getScheme()) && "pair".equals(deep.getHost())){
            try{
                String base=HubApi.origin(deep.getQueryParameter("host")+":"+deep.getQueryParameter("port"));
                String code=deep.getQueryParameter("code");
                if(code!=null && code.matches("[a-zA-Z0-9_-]{27}")){
                    address=base.substring(7);incoming=code;
                }
            }catch(Exception invalid){toast("配对地址无效，请手动输入。");}
        }
        if(retryAddress!=null)address=retryAddress;
        final String qrCode=incoming;
        this.incoming=null;
        ScrollView scroll=new ScrollView(this);
        scroll.setFillViewport(true);scroll.setBackgroundColor(BG);
        LinearLayout area=new LinearLayout(this);
        area.setOrientation(LinearLayout.VERTICAL);area.setGravity(Gravity.CENTER);
        area.setPadding(dp(24),dp(24),dp(24),dp(28));
        LinearLayout form=new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        area.addView(form,new LinearLayout.LayoutParams(-1,-2));
        area.addOnLayoutChangeListener((v,l,t,r,b,ol,ot,or,ob)->{
            int width=Math.min(dp(420),r-l-dp(48));
            if(width>0 && form.getLayoutParams().width!=width){
                ViewGroup.LayoutParams p=form.getLayoutParams();p.width=width;form.setLayoutParams(p);
            }
        });
        ImageView image=new ImageView(this);
        image.setImageResource(R.drawable.icon);image.setContentDescription("栖台");
        form.addView(image,new LinearLayout.LayoutParams(dp(58),dp(58)));
        TextView title=label("连接栖台",29,INK);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        add(form,title,20);
        final boolean first=qrCode==null&&!prefs.contains("token");
        if(first){
            add(form,label("把电脑里的项目带到手机。连接自己的电脑，或直接导入朋友分享的项目。",15,GRAY),6);
            if(MoveClient.available(this)){
                Button migrate=action("从旧版迁移",true);
                migrate.setOnClickListener(v->MoveClient.begin(this));
                add(form,migrate,12);
            }
            this.incoming=new LinearLayout(this);
            this.incoming.setOrientation(LinearLayout.VERTICAL);
            Button paste=action("导入分享",false);
            paste.setOnClickListener(v->pasteShare());
            add(form,paste,12);
            Button received=action("我收到的 · 接收分享链接",false);
            received.setOnClickListener(v->showReceived("",false));
            add(form,received,7);
            Button transfer=action("附近直传",false);
            transfer.setOnClickListener(v->direct());add(form,transfer,7);
            add(form,label("朋友分享的项目可直接导入，无需配对电脑。",14,GRAY),8);
            add(form,this.incoming,0);
            refreshImports();
        }
        LinearLayout pairing=new LinearLayout(this);
        pairing.setOrientation(LinearLayout.VERTICAL);
        if(first){
            Button reveal=action("连接我的电脑",true);
            LinearLayout.LayoutParams start=new LinearLayout.LayoutParams(-1,-2);
            start.topMargin=dp(16);
            form.addView(reveal,3,start);
            pairing.setVisibility(retryAddress==null?View.GONE:View.VISIBLE);
            if(retryAddress!=null)reveal.setText("收起电脑配对");
            reveal.setOnClickListener(v->{
                boolean show=pairing.getVisibility()!=View.VISIBLE;
                pairing.setVisibility(show?View.VISIBLE:View.GONE);
                reveal.setText(show?"收起电脑配对":"连接我的电脑");
                if(show)scroll.post(()->scroll.smoothScrollTo(0,reveal.getTop()));
            });
        }
        if(first)form.addView(pairing,4,new LinearLayout.LayoutParams(-1,-2));
        else add(form,pairing,0);
        add(pairing,label(qrCode==null?
                "1  在电脑打开栖台，点「连接手机」开启访问。\n2  同一网络可查找电脑，也可填写电脑显示的地址。\n3  输入一次性配对码，核对电脑指纹。":
                "已读取二维码。请确认地址属于自己的电脑，下一步核对指纹。",15,GRAY),12);
        add(pairing,label("电脑地址",14,INK),16);
        EditText host=field("例如 192.168.1.5:8787",address,false);
        host.setEnabled(qrCode==null);
        add(pairing,host,7);
        EditText pin=field("8 位数字","",true);
        if(qrCode==null){
            add(pairing,label("配对码",14,INK),17);
            pin.setLetterSpacing(0.1f);add(pairing,pin,7);
            pin.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
            pin.setImeOptions(android.view.inputmethod.EditorInfo.IME_ACTION_DONE);
        }
        CheckBox allow=new CheckBox(this);
        allow.setText("允许在后台检查项目与界面更新");allow.setTextSize(14);allow.setTextColor(GRAY);
        allow.setChecked(prefs.getBoolean("background",true));
        add(pairing,allow,12);
        Button go=action(qrCode==null?"连接电脑":"确认配对",true);
        add(pairing,go,12);
        TextView feedback=label("在外使用时，请先连接 Tailscale，填写电脑端对应的地址。",13,GRAY);
        feedback.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        feedback.setGravity(Gravity.CENTER);
        add(pairing,feedback,14);
        if(qrCode==null){
            Button find=action("查找局域网电脑",false);
            find.setOnClickListener(v->connections.find(selected->{
                if(!go.isEnabled() || viewId!=sequence)return;
                host.setText(selected);
                pin.setText("");
                feedback.setTextColor(TEAL);
                feedback.setText("已填入地址，请核对后输入配对码。");
                pin.requestFocus();
            }));
            pairing.addView(find,1,new LinearLayout.LayoutParams(-1,-2));
            if(prefs.contains("token")){
                Button received=action("我收到的 · 接收分享链接",false);
                received.setOnClickListener(v->showReceived("",false));
                add(pairing,received,8);
                Button transfer=action("附近直传",false);
                transfer.setOnClickListener(v->direct());add(pairing,transfer,8);
                Button verify=action("验证并切换地址（无需配对码）",false);
                verify.setOnClickListener(v->connections.diagnose(host.getText().toString()));
                add(pairing,verify,8);
            }
        }
        if(prefs.contains("token") || qrCode!=null){
            Button cancel=action(prefs.contains("token")?"返回项目库":"手动输入地址",false);
            cancel.setOnClickListener(v->{if(prefs.contains("token"))openLibrary();else setup(null,host.getText().toString());});
            add(form,cancel,12);
        }
        feedbackActions(form);
        scroll.addView(area);root.addView(scroll,new LinearLayout.LayoutParams(-1,-1));
        go.setOnClickListener(v->{
            final String code=qrCode!=null?qrCode:pin.getText().toString().trim();
            if(qrCode==null && !code.matches("[0-9]{8}")){
                pin.requestFocus();
                feedback.setText("请输入电脑端「连接手机」显示的 8 位数字配对码。");
                feedback.setTextColor(0xffb73b32);return;
            }
            final HubApi api;
            try{api=new HubApi(host.getText().toString(),"");}
            catch(IOException ex){feedback.setText(ex.getMessage());feedback.setTextColor(0xffb73b32);return;}
            getSystemService(android.view.inputmethod.InputMethodManager.class)
                    .hideSoftInputFromWindow(go.getWindowToken(),0);
            go.setEnabled(false);go.setText("正在连接…");feedback.setText("正在核对电脑身份…");feedback.setTextColor(TEAL);
            final boolean background=allow.isChecked();
            if(!BuildInfo.UNIVERSAL){
                pair(sequence,api,code,null,background,go,feedback);
                return;
            }
            new Thread(()->{
                try{
                    PairingIdentity identity=api.identity(prefs.getString("serverKey",""));
                    handler.post(()->{
                        if(sequence!=viewId || isFinishing() || isDestroyed())return;
                        Runnable cancel=()->{go.setText("重新连接");go.setEnabled(true);feedback.setText("已取消，配对码仍可使用。");};
                        new AlertDialog.Builder(this).setTitle("核对电脑指纹")
                            .setMessage(api.base.substring(7)+"\n\n"+identity.fingerprint+
                                "\n\n请与电脑上「连接手机」显示的指纹逐组核对。仅在完全一致时继续。配对将信任这台电脑签名的项目和栖台界面更新。仅连接自己的电脑，可在「应用更新」停用界面更新。")
                            .setNegativeButton("取消",(d,w)->cancel.run())
                            .setOnCancelListener(d->cancel.run())
                            .setPositiveButton("一致，确认配对",(d,w)->{
                                if(sequence==viewId)pair(sequence,api,code,identity,background,go,feedback);
                            }).show();
                    });
                }catch(Exception ex){pairError(sequence,go,feedback,ex);}
            },"qitai-identity").start();
        });
        pin.setOnEditorActionListener((v,action,event)->{if(go.isEnabled())go.performClick();return true;});
    }

    private void pairError(int sequence,Button go,TextView feedback,Exception error){
        handler.post(()->{
            if(sequence!=viewId)return;
            Feedback.record(this,"pair_fail");
            go.setText("重新连接");go.setEnabled(true);feedback.setTextColor(0xffb73b32);
            String message=error.getMessage();
            if(error instanceof java.net.SocketTimeoutException)
                message="连接超时，请检查电脑端是否已开启手机访问，确认两端处于同一网络。";
            else if(error instanceof java.net.SocketException || error instanceof java.net.UnknownHostException)
                message="无法连接电脑，请检查网络、电脑地址和访问端口。";
            else if(error instanceof org.json.JSONException)
                message="收到的配对信息格式有误，请确认电脑地址与栖台版本。";
            if(message!=null && message.contains("配对码"))
                message+="\n请用新二维码重新扫码，或手动输入新的 8 位配对码。";
            else if(error instanceof java.net.SocketException || error instanceof java.net.SocketTimeoutException
                    || error instanceof java.net.UnknownHostException)
                message+="\n同一网络可重新查找电脑。在外请检查两端的 Tailscale 和电脑端的手机访问开关。";
            feedback.setText(message!=null && message.matches("(?s).*[\\u4e00-\\u9fff].*") ?
                    message : "无法核对电脑身份，请检查地址、栖台版本和网络。");
        });
    }

    private void pair(int sequence,HubApi api,String code,PairingIdentity identity,
                      boolean background,Button go,TextView feedback){
        feedback.setText("正在验证配对…");
        new Thread(()->{
            try{
                String token=api.pair(code);
                HubApi authenticated=new HubApi(api.base,token);
                try {
                    if(BuildInfo.UNIVERSAL)authenticated.validatePair(identity);
                    else if(authenticated.release(0,0,false)==null)throw new IOException();
                } catch(Exception ex) {
                    throw new IOException(BuildInfo.UNIVERSAL?"无法验证配对电脑，请重新核对指纹并生成新配对码。":
                            "无法验证电脑签名。请使用这台电脑生成的栖台安装包和新配对码。");
                }
                handler.post(()->{
                    if(sequence!=viewId)return;
                    SharedPreferences.Editor edit=connections.authorizedAddress(api.base).putString("token",token)
                            .putBoolean("background",background);
                    if(BuildInfo.UNIVERSAL){
                        String pinned=prefs.getString("serverKey","");
                        if(!pinned.isEmpty() && !identity.encoded.equals(pinned)){
                            pairError(sequence,go,feedback,new IOException("已绑定其他电脑。"));
                            return;
                        }
                        edit.putString("serverKey",identity.encoded).putString("fingerprint",identity.fingerprint);
                        if(!prefs.contains("uiSource"))edit.putString("uiSource","pc");
                    }
                    Routes.clear(edit).apply();
                    Feedback.record(this,"pair");
                    try{local=HubApi.store(this);}catch(IOException ex){toast("暂时使用内置界面。");}
                    MessageJob.schedule(this);
                    loadDownloads();
                    UpdateJob.schedule(this);
                    getSystemService(android.view.inputmethod.InputMethodManager.class)
                            .hideSoftInputFromWindow(go.getWindowToken(),0);
                    openLibrary();
                });
            }catch(Exception ex){pairError(sequence,go,feedback,ex);}
        },"qitai-pair").start();
    }

    private String mime(String path){
        if(path.endsWith(".js"))return "text/javascript";
        if(path.endsWith(".css"))return "text/css";
        if(path.endsWith(".svg"))return "image/svg+xml";
        if(path.endsWith(".png"))return "image/png";
        if(path.endsWith(".webmanifest"))return "application/manifest+json";
        return "text/html";
    }

    private WebResourceResponse deny(){
        return new WebResourceResponse("text/plain","UTF-8",403,"Forbidden",Collections.emptyMap(),new ByteArrayInputStream(new byte[0]));
    }

    private void routeSettings(){
        final String[] modes={"auto","tail","manual"};
        int current=Arrays.asList(modes).indexOf(Routes.mode(prefs));
        new AlertDialog.Builder(this).setTitle("连接方式")
                .setSingleChoiceItems(new String[]{"自动选择 · 局域网优先","远程优先","仅当前地址"},current,(dialog,index)->{
                    dialog.dismiss();
                    Routes.setMode(prefs,modes[index]);
                    disconnectWatcher();
                    routeLabel();
                    routes.request();
                }).setNegativeButton("取消",null).show();
    }

    private void routeLabel(){
        if(page==null || !ready)return;
        page.evaluateJavascript("window.qitaiRouteStatus && window.qitaiRouteStatus("+
                JSONObject.quote(Routes.mode(prefs))+","+Routes.isTail(prefs,renderedBase)+")",null);
    }

    private void routeSelected(String address){
        if(!foreground || page==null || !ready || !Routes.trusted(prefs,address))return;
        if(address.equals(renderedBase)){
            routeLabel();
            watch(false);
            return;
        }
        if(changing==viewId)return;
        final int sequence=changing=viewId;
        disconnectWatcher();
        page.evaluateJavascript("window.qitaiCaptureRoute && window.qitaiCaptureRoute()",value->{
            if(sequence!=viewId)return;
            changing=-1;
            if(!foreground || !Routes.trusted(prefs,address))return;
            if(value!=null && value.length()<16384){
                try{resumeRoute=new JSONObject(value);}catch(Exception invalid){resumeRoute=null;}
            }
            openLibrary();
        });
    }

    private WebResourceResponse routeBlocked(boolean revoked){
        return new WebResourceResponse("application/json","UTF-8",revoked?401:503,
                revoked?"Unauthorized":"Unavailable",Collections.singletonMap("Cache-Control","no-store"),
                new ByteArrayInputStream("{}".getBytes(StandardCharsets.UTF_8)));
    }

    /** Only the pinned local files render in the manager. The HTTP API stays on its ordinary origin. */
    private void openLibrary(){
        incoming=null;
        int sequence=++viewId;
        ready=false;later=false;
        connections.reset();
        disconnectWatcher();
        clear();
        final String base=prefs.getString("base","");
        final String token=prefs.getString("token","");
        renderedBase=base;
        final String openMessage=pendingMessage;
        final JSONObject carry=resumeRoute;
        resumeRoute=null;
        if(foreground)routes.resume();
        final Uri origin=Uri.parse(base);
        final BundleStore viewStore=local;
        final int version=viewStore.active();
        banner=new LinearLayout(this);
        banner.setVisibility(View.GONE);banner.setBackgroundColor(0xffdef4eb);
        banner.setGravity(Gravity.CENTER_VERTICAL);banner.setPadding(dp(12),dp(3),dp(8),dp(3));
        root.addView(banner);
        createPage();
        page.getSettings().setCacheMode(WebSettings.LOAD_NO_CACHE);
        page.setWebViewClient(new WebViewClient(){
            private boolean same(Uri uri){
                return "http".equals(uri.getScheme()) && origin.getEncodedAuthority().equals(uri.getEncodedAuthority());
            }
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request){
                Uri uri=request.getUrl();
                if(!same(uri))return deny();
                String path=uri.getEncodedPath();
                if(path==null)return deny();
                if("POST".equals(request.getMethod()) && path.startsWith("/api/") && !request.isForMainFrame()){
                    // The signed manager sends device credentials only on API calls.
                    boolean authenticated=false;
                    for(String key:request.getRequestHeaders().keySet())
                        if("X-Device".equalsIgnoreCase(key) || "X-Qitai".equalsIgnoreCase(key))authenticated=true;
                    if(!authenticated)return null;
                    if(!token.equals(prefs.getString("token","")))return routeBlocked(true);
                    try{
                        if(!Routes.trusted(prefs,base))Routes.resolve(prefs);
                        if(!Routes.trusted(prefs,base) || !token.equals(prefs.getString("token",""))){
                            handler.post(routes::request);
                            return routeBlocked(false);
                        }
                        return null;
                    }catch(HubApi.Unpaired revoked){return routeBlocked(true);}
                    catch(IOException offline){return routeBlocked(false);}
                }
                if(!"GET".equals(request.getMethod()) || !path.startsWith("/"))return deny();
                if(path.startsWith("/__inbox/") && !request.isForMainFrame()){
                    if(!token.equals(prefs.getString("token","")))return deny();
                    try{return new Messages(MainActivity.this).response(path,request);}
                    catch(Exception invalid){return deny();}
                }
                String file=path.equals("/")?"index.html":path.substring(1);
                if(request.isForMainFrame() && !"index.html".equals(file))return deny();
                try{
                    byte[] bytes=viewStore.read(version,file);
                    if("app.js".equals(file)){
                        JSONObject env=new JSONObject().put("version",viewStore.wire(version)).put("token",token).put("diagnostics",true);
                        env.put("shareCenter",true).put("shareImport",true).put("directTransfer",true).put("routing",true).put("routeMode",Routes.mode(prefs)).put("routeTail",Routes.isTail(prefs,base));
                        if(carry!=null)env.put("resumeRoute",carry);
                        env.put("addressSwitch",true).put("inbox",true).put("pendingMessage",openMessage);
                        String prior=connections.previousAddress();
                        if(!prior.isEmpty())env.put("previousAddress",prior.substring(7));
                        env.put("unified",true).put("appVersion",BuildInfo.SHELL_NAME);
                        env.put("feedback",true).put("feedbackStats",true).put("feedbackAdd",true);
                        if(BuildInfo.UNIVERSAL)env.put("universal",true);
                        if(downloads!=null)env.put("offline",true).put("downloads",downloads.rows());
                        byte[] preface=("window.QitaiAndroid="+env+";\n").getBytes(StandardCharsets.UTF_8);
                        byte[] combined=Arrays.copyOf(preface,preface.length+bytes.length);
                        System.arraycopy(bytes,0,combined,preface.length,bytes.length);
                        bytes=combined;
                    }
                    Map<String,String> headers=new HashMap<>();
                    headers.put("Cache-Control","no-store");
                    headers.put("Referrer-Policy","no-referrer");
                    headers.put("X-Content-Type-Options","nosniff");
                    headers.put("Content-Security-Policy","default-src 'self'; img-src 'self' data: blob:; media-src 'self' data: blob:; frame-src 'none'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'none'");
                    return new WebResourceResponse(mime(file),file.endsWith(".png")?null:"UTF-8",200,"OK",headers,new ByteArrayInputStream(bytes));
                }catch(Exception ex){return deny();}
            }
            @Override public boolean shouldOverrideUrlLoading(WebView view,WebResourceRequest req){
                if(!req.isForMainFrame())return true;
                Uri dest=req.getUrl();
                if("qitai".equals(dest.getScheme())){
                    if(view!=page || sequence!=viewId)return true;
                    String task=dest.getHost();
                    if("qitai://feedback-add".equals(dest.toString())){
                        if(foreground && ready)Feedback.record(MainActivity.this,"add");
                        return true;
                    }
                    if("feedback".equals(task) || "feedback-stats".equals(task)){
                        if(foreground && ready)Feedback.navigate(MainActivity.this,dest,req.hasGesture());
                        return true;
                    }
                    if("inbox".equals(task)){inbox(dest);return true;}
                    if("received".equals(task)){
                        if(foreground)receivedAction(dest);
                        return true;
                    }
                    if("reader".equals(task)){
                        startActivity(new Intent(MainActivity.this,ReaderActivity.class).setData(dest));
                        return true;
                    }
                    if("offline".equals(task))offlineAction(dest);
                    else if("updates".equals(task))updates();
                    else if("diagnose".equals(task) && view==page && sequence==viewId){
                        List<String> targets=dest.getQueryParameters("address");
                        if(targets.isEmpty())connections.diagnose();
                        else if(targets.size()==1 && targets.get(0).length()<=64)connections.diagnose(targets.get(0));
                        else toast("电脑地址无效，请重新输入。");
                    }
                    else if("routes".equals(task) && view==page && sequence==viewId)routeSettings();
                    else if("recover".equals(task) && foreground && sequence==viewId){
                        routes.request();
                        if(!"manual".equals(Routes.mode(prefs)))connections.recover();
                    }
                    else if("opened".equals(task) && sequence==viewId && view==page &&
                            openMessage.equals(pendingMessage))pendingMessage="";
                    else if("connect".equals(task))handler.post(()->setup(null));
                    else if("forget".equals(task)){
                        // Keep offline origins and the data signer, even after explicit disconnect.
                        Routes.clear(prefs.edit()).remove("token").remove("base").remove("previousBase").remove("background")
                                .remove(Messages.CLICK).remove(Messages.ENABLED).remove(Messages.SECRET).remove(Messages.RELAY).apply();
                        MessageJob.schedule(MainActivity.this);
                        getSystemService(android.app.NotificationManager.class).cancelAll();
                        UpdateJob.schedule(MainActivity.this);
                        handler.post(()->setup(null));
                    }
                    else if("browser".equals(task) && dest.getQueryParameter("url")!=null)external(Uri.parse(dest.getQueryParameter("url")));
                    return true;
                }
                if(same(dest))return false;
                if("http".equals(dest.getScheme()) && origin.getHost().equals(dest.getHost())
                        && dest.getPort()>1023 && dest.getUserInfo()==null && "/__qitai_enter".equals(dest.getPath())){
                    startActivity(new Intent(MainActivity.this,ProjectActivity.class).setData(dest)
                            .putExtra("manager",origin.getAuthority()));
                }else{external(dest);}
                return true;
            }
            @Override public void onPageFinished(WebView view,String url){
                if(view!=page || sequence!=viewId)return;
                confirmRendered(view,sequence);
            }
        });
        page.loadUrl(base+"/");
        handler.postDelayed(()->{
            if(ready || sequence!=viewId || page==null)return;
            if(version>BuildInfo.BUILTIN_VERSION){
                try{local.rollback();toast("未能载入新版，已恢复上个版本。");openLibrary();return;}
                catch(IOException ignored){}
            }
            new AlertDialog.Builder(this).setTitle("栖台未能启动")
                .setMessage("请检查系统 WebView 是否已更新。")
                .setPositiveButton("重试",(d,w)->openLibrary())
                .setNeutralButton("意见反馈",(d,w)->Feedback.open(this))
                .setNegativeButton("重新配对",(d,w)->setup(null)).show();
        },12000);
    }

    private void confirmRendered(WebView view,int sequence){
        if(ready || page!=view || sequence!=viewId)return;
        // Offline recovery controls are a valid shell too. A spinner alone is not.
        view.evaluateJavascript("Boolean(window.qitaiReady && window.QitaiAndroid && document.styleSheets.length && document.querySelector('#shell button'))",value->{
            if(ready || sequence!=viewId)return;
            if(!"true".equals(value)){
                handler.postDelayed(()->confirmRendered(view,sequence),300);
                return;
            }
            try{local.confirm();}catch(IOException ignored){toast("未能保存更新状态。");}
            ready=true;
            refreshImports();
            root.post(this::offerShare);
            routes.request();
            checkMessages();
            refreshDownloads();
            checkProjects();
            showPending();
            watch(false);
        });
    }

    private final Runnable reconcileDownloads=this::refreshDownloads;
    private boolean reconciling;
    private String preparingShare;
    private void preparedProject(org.json.JSONArray rows){
        if(preparingShare==null)return;
        String id=preparingShare;
        for(int i=0;i<rows.length();i++){
            JSONObject row=rows.optJSONObject(i);
            if(row!=null && id.equals(row.optString("id"))){
                if(row.optBoolean("busy"))return;
                if(!row.optString("error").isEmpty()){
                    preparingShare=null;
                    toast("请先在离线项目中完成下载再分享。");return;
                }
            }
        }
        preparingShare=null;
        if(downloads.installed(id)){
            startActivity(new Intent(this,DirectActivity.class).putExtra("offline",id));
        }
    }

    private void refreshDownloads(){
        handler.removeCallbacks(reconcileDownloads);
        if(!ready || page==null || downloads==null || !foreground)return;
        org.json.JSONArray rows=downloads.rows();
        preparedProject(rows);
        boolean busy=false;
        for(int i=0;i<rows.length();i++){
            org.json.JSONObject row=rows.optJSONObject(i);
            if(row!=null && row.optBoolean("busy")){busy=true;break;}
        }
        // WebView can discard an evaluation during a custom-scheme navigation.
        // Reconcile with the actual queue while active and once after completion.
        if(busy || reconciling)handler.postDelayed(reconcileDownloads,busy?1500:650);
        reconciling=busy;
        page.evaluateJavascript("window.qitaiDownloadsChanged && window.qitaiDownloadsChanged("+rows+")",null);
    }

    private void checkProjects(){
        handler.removeCallbacks(projectPoll);
        if(!ready || !foreground || checkingProjects || downloads==null || !prefs.contains("token"))return;
        try{
            HubApi api=new HubApi(prefs.getString("base",""),prefs.getString("token",""));
            checkingProjects=true;
            downloads.checkAll(api,()->{
                checkingProjects=false;
                if(ready && foreground)handler.postDelayed(projectPoll,60000);
            });
        }catch(IOException ignored){}
    }

    private static String amount(long bytes){
        if(bytes>=1073741824L)return String.format(Locale.ROOT,"%.2f GiB",bytes/1073741824.0);
        if(bytes>=1048576L)return String.format(Locale.ROOT,"%.1f MiB",bytes/1048576.0);
        return Math.max(1,(bytes+1023)/1024)+" KiB";
    }

    private void offlineAction(Uri uri){
        String id=uri.getQueryParameter("id"),op=uri.getQueryParameter("op");
        if("reconnect".equals(op)){checkProjects();return;}
        if(downloads==null || id==null || !id.matches("[a-f0-9]{16}"))return;
        int sequence=viewId;
        try{
            boolean shareAfter="download-share".equals(op);
            if("download".equals(op)||shareAfter){
                downloads.request(id,(name,size,missing,accept,decline)->{
                    if(isFinishing() || isDestroyed() || sequence!=viewId){decline.run();return;}
                    String detail="项目大小 "+amount(size)+"，本次需下载 "+(missing==0?"0 B":amount(missing))+"。\n\n"+
                        "连接电脑时会自动下载变化的文件，可能使用移动数据。只保存项目资源，外部网络和后端功能离线时不可用。";
                    if(shareAfter)detail+="\n\n下载结束后会显示分享清单。确认开始直传前，其他人无法获取项目。";
                    new AlertDialog.Builder(this).setTitle("下载「"+name+"」到手机？").setMessage(detail)
                            .setNegativeButton("取消",(d,w)->decline.run()).setOnCancelListener(d->decline.run())
                            .setPositiveButton("开始下载",(d,w)->{
                                if(shareAfter)preparingShare=id;
                                accept.run();
                            }).show();
                });
            }else if("sync".equals(op)){
                if(downloads.installed(id))downloads.request(id,null);
            }else if("remove".equals(op))downloads.remove(id);
            else if("cancel".equals(op))downloads.cancel(id);
            else if("open".equals(op)){
                startActivity(new Intent(this,ProjectActivity.class).putExtra("offline",id));
            }
        }catch(Exception ex){toast("离线项目暂时不可用，请重试。");}
    }

    private void showPending(){
        if(!ready || banner==null)return;
        int version=local.wire(local.pending());
        banner.removeAllViews();
        if(version==0 || later){banner.setVisibility(View.GONE);return;}
        TextView title=label("新版 v"+version+" 已下载",14,TEAL);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        banner.addView(title,new LinearLayout.LayoutParams(0,-2,1));
        TextView laterButton=label("  稍后  ",14,GRAY);
        laterButton.setOnClickListener(v->{later=true;showPending();toast("下次启动时自动更新");});
        banner.addView(laterButton,new LinearLayout.LayoutParams(-2,dp(48)));
        TextView applyButton=label("  立即启用  ",14,TEAL);
        applyButton.setTypeface(Typeface.DEFAULT_BOLD);
        applyButton.setOnClickListener(v->apply());
        banner.addView(applyButton,new LinearLayout.LayoutParams(-2,dp(48)));
        banner.setVisibility(View.VISIBLE);
    }

    private void apply(){
        try{local.activate();openLibrary();}
        catch(IOException invalid){toast("未能启用新版本，继续使用旧版。");}
    }
    private void updates(){
        int next=local.wire(local.pending());
        String note=prefs.getString("notes","");
        LinearLayout form=new LinearLayout(this);
        form.setOrientation(LinearLayout.VERTICAL);
        form.setPadding(dp(24),dp(6),dp(24),dp(4));
        TextView summary=new TextView(this);
        summary.setTextSize(15);
        String source=HubApi.source(prefs);
        if(BuildInfo.UNIVERSAL)summary.setText("栖台 "+BuildInfo.SHELL_NAME+" · "+
                (local.wire(local.active())==0?"内置界面":"界面 v"+local.wire(local.active()))+
                "\n电脑指纹  "+prefs.getString("fingerprint","")+
                "\n\n"+(next>0?"界面 v"+next+" 已下载，下次打开时启用。":
                    "项目会独立同步。界面更新下载后可立即启用，原生功能需要覆盖安装。"));
        else summary.setText("本机版本  v"+local.active()+"    ·    Android "+BuildInfo.SHELL_NAME+"\n\n"+
                (next>0?"v"+next+" 已下载，重启后自动启用。"+(note.isEmpty()?"":"\n"+note):
                    "在电脑的「设置 → 安卓 App 更新」中发布。App 打开时会自动接收更新。"));
        add(form,summary,12);
        CheckBox background=new CheckBox(this);
        background.setText("允许在后台检查项目与界面更新");
        background.setChecked(prefs.getBoolean("background",false));
        background.setOnCheckedChangeListener((v,enabled)->{
            prefs.edit().putBoolean("background",enabled).apply();
            UpdateJob.schedule(this);
        });
        add(form,background,14);
        ScrollView scroll=new ScrollView(this);
        scroll.addView(form);
        AlertDialog.Builder menu=new AlertDialog.Builder(this).setTitle("应用更新").setView(scroll)
                .setNegativeButton("关闭",null);
        if(local.enabled())menu.setPositiveButton(next>0?"立即启用":"检查界面更新",(d,w)->{
            if(local.pending()!=0)apply();
            else{disconnectWatcher();toast("正在检查界面更新…");watch(true);}
        });
        if(BuildInfo.UNIVERSAL){
            String title=source.equals("pc")?"配对电脑":source.equals("publisher")?"发行方":"仅内置界面";
            Button channel=action("更新来源 · "+title,false);
            add(form,channel,6);
            Button check=action("检查 APK 更新",false);
            add(form,check,6);
            Button projects=action("检查项目更新",false);
            add(form,projects,6);
            channel.setOnClickListener(v->{updateMenu.dismiss();sources();});
            check.setOnClickListener(v->{updateMenu.dismiss();connections.checkUpdate();});
            projects.setOnClickListener(v->{updateMenu.dismiss();checkProjects();});
        }
        feedbackActions(form);
        if(local.active()>BuildInfo.BUILTIN_VERSION){
            menu.setNeutralButton("回退版本",(d,w)->new AlertDialog.Builder(this)
                .setMessage("恢复上一个可用版本？项目和配对信息会保留。")
                .setNegativeButton("取消",null)
                .setPositiveButton("回退",(dialog,which)->{
                    try{local.rollback();openLibrary();}catch(IOException ex){toast("回退失败。");}
                }).show());
        }
        updateMenu=menu.show();
    }

    private AlertDialog updateMenu;
    private void sources(){
        String[] titles={"配对电脑 · 签名界面更新","仅内置界面 · 继续同步项目","发行方 · "+BuildInfo.FEED};
        String[] keys={"pc","builtin","publisher"};
        new AlertDialog.Builder(this).setTitle("界面更新来源")
            .setItems(Arrays.copyOf(titles,BuildInfo.FEED.isEmpty()?2:3),(d,index)->{
                String key=keys[index];
                if(key.equals(HubApi.source(prefs)))return;
                String text=index==1?"返回安装包内的界面。原项目和配置会保留。":
                    "将允许此来源签名的界面访问项目与配对数据。仅在信任并核对来源后启用。\n\n"+
                    (index==0?"配对电脑  "+prefs.getString("fingerprint",""):BuildInfo.FEED);
                new AlertDialog.Builder(this).setTitle("切换界面来源？").setMessage(text)
                    .setNegativeButton("取消",null)
                    .setPositiveButton("确认切换",(a,b)->changeSource(key)).show();
            }).setNegativeButton("取消",null).show();
    }
    private void changeSource(String key){
        disconnectWatcher();
        String old=HubApi.source(prefs);
        prefs.edit().putString("uiSource",key).remove("notes").apply();
        try{local=HubApi.store(this);openLibrary();}
        catch(IOException ex){prefs.edit().putString("uiSource",old).apply();toast("切换失败，仍使用原来源。");}
    }

    private void disconnectWatcher(){
        handler.removeCallbacks(retry);
        HubApi client=watching;
        watching=null;
        if(client!=null)new Thread(client::cancel,"qitai-disconnect").start();
    }

    private void watch(boolean manual){
        if(!ready || watching!=null || !foreground || !prefs.contains("token"))return;
        if(BuildInfo.UNIVERSAL && !prefs.contains("uiSource")){
            prefs.edit().putString("uiSource","builtin").apply();
            new AlertDialog.Builder(this).setTitle("启用动态更新？")
                .setMessage("是否信任原配对电脑发布的签名界面？请核对电脑指纹 "+prefs.getString("fingerprint","")+
                    "。界面可以访问项目与配对数据。你也可以稍后在设置中启用，项目同步不受影响。")
                .setNegativeButton("仅内置界面",null)
                .setPositiveButton("信任并启用",(d,w)->changeSource("pc")).show();
            return;
        }
        if(!local.enabled())return;
        final BundleStore target=local;
        final boolean publisher="publisher".equals(HubApi.source(prefs));
        handler.removeCallbacks(retry);
        final HubApi api;
        try{api=publisher?HubApi.feedClient():new HubApi(prefs.getString("base",""),prefs.getString("token",""));}
        catch(IOException e){return;}
        watching=api;
        new Thread(()->{
            try{
                if(!publisher){
                    if(!Routes.trusted(prefs,api.base) && !api.base.equals(Routes.resolve(prefs).base))
                        throw new IOException();
                    if(!Routes.trusted(prefs,api.base))throw new IOException();
                }
                BundleStore.Release downloaded=publisher?api.publisher(target):api.check(target,!manual);
                handler.post(()->{
                    if(watching!=api)return;
                    watching=null;
                    if(downloaded!=null){
                        prefs.edit().putString("notes",downloaded.notes).apply();
                        later=false;
                    }else if(manual && local.pending()==0)toast("当前没有可用的新版本。");
                    showPending();
                    handler.postDelayed(retry,publisher?900000:350);
                });
            }catch(Exception e){
                handler.post(()->{
                    if(watching!=api)return;
                    watching=null;
                    if(e instanceof HubApi.Unpaired){if(manual)toast("需要重新配对。");return;}
                    if(manual)toast(publisher?"暂时无法获取或验证发行方更新。":"检查或校验失败，请确认已连接正确的电脑。");
                    handler.postDelayed(retry,publisher?120000:30000);
                });
            }
        },"qitai-watch").start();
    }
    @Override protected void onActivityResult(int request,int result,Intent data){
        if(request==MoveClient.REQUEST){MoveClient.receive(this,result,data);return;}
        super.onActivityResult(request,result,data);
    }
    @Override public void onBackPressed(){
        if(page==null){if(local!=null && prefs.contains("token"))openLibrary();else finish();return;}
        page.evaluateJavascript("(function(){const m=document.querySelector('dialog[open]');if(m){m.close();return true}return false})()",
                value->{if(!"true".equals(value))finish();});
    }
    @Override protected void onResume(){
        super.onResume();foreground=true;
        maySuggest=pendingMessage.isEmpty();
        if(routes==null)return;
        refreshImports();root.post(this::offerShare);
        if(page!=null){page.onResume();routes.resume();}
        if(ready){
            showPending();watch(false);refreshDownloads();checkProjects();
            MessageJob.schedule(this);
            checkMessages();
            inboxChanged(viewId);
        }
    }
    @Override protected void onPause(){
        foreground=false;maySuggest=false;
        if(routes!=null)routes.pause();
        if(connections!=null)connections.reset();
        handler.removeCallbacks(projectPoll);
        handler.removeCallbacks(reconcileDownloads);
        handler.removeCallbacks(messagePoll);
        disconnectWatcher();
        if(page!=null)page.onPause();
        super.onPause();
    }
    @Override protected void onDestroy(){
        ++viewId;foreground=false;ready=false;handler.removeCallbacksAndMessages(null);
        if(routes!=null)routes.close();
        edits.shutdown();
        if(connections!=null)connections.reset();
        if(downloads!=null)downloads.detach(downloadListener);
        disconnectWatcher();
        super.onDestroy();
    }
}

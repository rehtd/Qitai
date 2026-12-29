package cn.qitai.hub;

import android.graphics.*;
import android.graphics.pdf.PdfRenderer;
import android.net.Uri;
import android.os.*;
import android.view.Gravity;
import android.webkit.*;
import android.widget.*;
import java.io.*;
import java.util.*;
import org.json.*;

/** A confirmed local copy. No pairing bridge, filesystem access, HTTP fallback or JS file picker. */
public final class SharedProjectActivity extends Screen {
    private static final String CSP="default-src 'none'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval'; "+
            "style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data: blob:; font-src 'self' data:; "+
            "media-src 'self' blob: data:; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; "+
            "form-action 'none'; worker-src 'none'";
    private final Map<String,JSONObject> rows=new HashMap<>();
    private ShareStore.Saved saved;
    private String host,entry;
    private boolean web;
    private int pdfSequence;
    private PermissionRequest pendingAudio;
    private android.app.AlertDialog audioPrompt;
    private boolean recordingAllowed;
    private static final int MIC=2302;

    // Only a verified, imported HTML project on its dedicated HTTPS origin. Never
    // forward arbitrary resource names or retain this grant across projects.
    private boolean audioEligible(PermissionRequest request){
        if(!web||page==null||isFinishing()||isDestroyed()||page.getUrl()==null||
                !ours(Uri.parse(page.getUrl()))||!ours(request.getOrigin()))return false;
        String[] resources=request.getResources();
        return resources.length==1 && PermissionRequest.RESOURCE_AUDIO_CAPTURE.equals(resources[0]);
    }
    private void answerAudio(boolean allow){
        PermissionRequest request=pendingAudio;pendingAudio=null;
        if(request==null)return;
        if(allow && audioEligible(request) &&
                checkSelfPermission(android.Manifest.permission.RECORD_AUDIO)==android.content.pm.PackageManager.PERMISSION_GRANTED){
            recordingAllowed=true;
            request.grant(new String[]{PermissionRequest.RESOURCE_AUDIO_CAPTURE});
        }else request.deny();
    }
    private void microphone(PermissionRequest request){
        if(pendingAudio!=null||!hasWindowFocus()||!audioEligible(request)){request.deny();return;}
        pendingAudio=request;
        audioPrompt=new android.app.AlertDialog.Builder(this).setTitle("允许项目使用麦克风？")
            .setMessage("「"+saved.manifest.optString("title")+"」正在请求录音。仅在信任该项目时允许。授权限本次打开，离开后结束。")
            .setNegativeButton("不允许",(d,w)->answerAudio(false))
            .setOnCancelListener(d->answerAudio(false))
            .setPositiveButton("本次允许",(d,w)->{
                if(pendingAudio!=request)return;
                if(checkSelfPermission(android.Manifest.permission.RECORD_AUDIO)!=android.content.pm.PackageManager.PERMISSION_GRANTED)
                    requestPermissions(new String[]{android.Manifest.permission.RECORD_AUDIO},MIC);
                else answerAudio(true);
            }).show();
    }
    @Override public void onRequestPermissionsResult(int code,String[] permissions,int[] results){
        super.onRequestPermissionsResult(code,permissions,results);
        if(code==MIC)answerAudio(results.length==1 && results[0]==android.content.pm.PackageManager.PERMISSION_GRANTED);
    }
    @Override protected void onStop(){
        super.onStop();
        if(recordingAllowed && page!=null){
            clear();finish();
        }
    }
    @Override protected void onDestroy(){
        if(audioPrompt!=null)audioPrompt.dismiss();
        answerAudio(false);
        super.onDestroy();
    }

    private static String mime(String name){
        String s=ShareProtocol.ext(name);
        switch(s){
            case "htm":case "html":return "text/html";
            case "mjs":case "js":return "text/javascript";
            case "css":return "text/css";
            case "json":case "topojson":return "application/json";
            case "webmanifest":return "application/manifest+json";
            case "svg":return "image/svg+xml";
            case "wasm":return "application/wasm";
            case "woff2":case "woff":case "otf":case "ttf":return "font/"+s;
            case "m4a":return "audio/mp4";
            case "ogg":case "oga":case "opus":return "audio/ogg";
            case "glb":return "model/gltf-binary";
            case "gltf":return "model/gltf+json";
            default:
                String type=MimeTypeMap.getSingleton().getMimeTypeFromExtension(s);
                return type==null?"application/octet-stream":type;
        }
    }
    static String passive(String path){
        String ext=ShareProtocol.ext(path);
        if(ext.matches("txt|md|json|csv|tsv|yaml|yml|toml"))return "text";
        if(ext.equals("pdf"))return "pdf";
        if(ext.matches("png|jpg|jpeg|bmp|gif|webp|apng|avif|ico"))return "img";
        if(ext.matches("mp3|ogg|oga|wav|m4a|aac|flac|opus"))return "audio";
        if(ext.matches("mp4|webm|mov|m4v|ogv"))return "video";
        return "";
    }
    @Override protected void onCreate(Bundle state){
        super.onCreate(state);
        initLayout();
        root.addView(label("正在校验本机副本…",16,GRAY));
        String id=getIntent().getStringExtra("record"),copy=getIntent().getStringExtra("copy");
        int asset=getIntent().getIntExtra("asset",-1);
        ShareStore.WORKER.execute(()->{
            try{
                ShareStore store=new ShareStore(getNoBackupFilesDir());
                ShareStore.Saved local=store.saved(id,copy,asset<0);
                ShareProtocol.valid(local!=null&&!local.dirty());
                JSONObject info=local.manifest;
                boolean site=asset<0;
                JSONArray files=info.getJSONArray("files");
                String name=site?info.getString("entry"):files.getJSONObject(asset).getString("path");
                ShareProtocol.valid(site?"web".equals(info.getString("kind")):!passive(name).isEmpty());
                for(int i=0;i<files.length();i++){
                    JSONObject row=files.getJSONObject(i);
                    if(site||i==asset)rows.put(row.getString("path"),row);
                }
                String origin="r"+ShareProtocol.digest(id+store.get(id).getString("key")).substring(0,38)+".shared.invalid";
                runOnUiThread(()->{
                    if(isFinishing()||isDestroyed())return;
                    saved=local;web=site;host=origin;entry=name;
                    try{show();}catch(Exception e){failure();}
                });
            }catch(Exception unavailable){runOnUiThread(this::failure);}
        });
    }
    private void failure(){
        if(isDestroyed()||isFinishing())return;
        toast("副本不完整或该格式不可预览，原文件已保留。");finish();
    }
    private void show() throws Exception {
        clear();
        LinearLayout bar=new LinearLayout(this);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        TextView back=label("  ‹ 返回  ",17,TEAL);
        back.setOnClickListener(v->finish());
        bar.addView(back,new LinearLayout.LayoutParams(-2,dp(48)));
        TextView title=label("本机 · "+(web?saved.manifest.optString("title"):entry),14,INK);
        title.setSingleLine();title.setEllipsize(android.text.TextUtils.TruncateAt.END);
        bar.addView(title,new LinearLayout.LayoutParams(0,dp(48),1));root.addView(bar);
        if(web)projectControls(bar);
        String type=web?"":passive(entry);
        if(type.equals("pdf")){showPdf(0);return;}
        if(type.equals("text")){
            File source=ShareStore.file(saved.directory,rows.get(entry));
            ScrollView scroll=new ScrollView(this);
            TextView text=label("读取中…",16,INK);
            text.setPadding(dp(18),dp(12),dp(18),dp(12));text.setTextIsSelectable(true);
            scroll.addView(text);root.addView(scroll);
            ShareStore.WORKER.execute(()->{
                try(InputStream in=new FileInputStream(source)){
                    byte[] data=new byte[(int)Math.min(source.length(),262144)];
                    new DataInputStream(in).readFully(data);
                    String literal=new String(data,java.nio.charset.StandardCharsets.UTF_8);
                    runOnUiThread(()->text.setText(literal+(source.length()>data.length?"\n\n仅展示前 256 KiB。":"")));
                }catch(Exception e){runOnUiThread(this::failure);}
            });
            return;
        }
        page=new WebView(this);
        WebSettings cfg=page.getSettings();
        cfg.setJavaScriptEnabled(web);cfg.setDomStorageEnabled(web);
        cfg.setAllowFileAccess(false);cfg.setAllowContentAccess(false);
        cfg.setBlockNetworkLoads(true);cfg.setCacheMode(WebSettings.LOAD_NO_CACHE);
        cfg.setGeolocationEnabled(false);cfg.setJavaScriptCanOpenWindowsAutomatically(false);
        cfg.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        cfg.setBuiltInZoomControls(true);cfg.setDisplayZoomControls(false);
        cfg.setUseWideViewPort(true);cfg.setLoadWithOverviewMode(true);
        page.setWebChromeClient(new WebChromeClient(){
            @Override public void onPermissionRequest(PermissionRequest request){microphone(request);}
            @Override public void onPermissionRequestCanceled(PermissionRequest request){
                if(request==pendingAudio){
                    pendingAudio=null;
                    if(audioPrompt!=null)audioPrompt.dismiss();
                }
            }
        });
        if(web)downloads=new ProjectDownloads(this, origin -> ("https://"+host).equals(origin));
        page.setWebViewClient(new WebViewClient(){
            @Override public void onPageStarted(WebView v,String url,Bitmap icon){
                if(downloads!=null)downloads.reset();
            }
            @Override public void onPageFinished(WebView v,String url){
                if(downloads!=null)downloads.ready(url);
            }
            @Override public boolean shouldOverrideUrlLoading(WebView v,WebResourceRequest r){
                return !r.isForMainFrame()||!ours(r.getUrl());
            }
            @Override public WebResourceResponse shouldInterceptRequest(WebView v,WebResourceRequest r){
                try{return local(r);}
                catch(ShareProtocol.Invalid invalid){
                    runOnUiThread(()->{if(!isFinishing()&&!isDestroyed())failure();});
                    return blocked();
                }catch(Exception e){return blocked();}
            }
            @Override public void onReceivedSslError(WebView v,SslErrorHandler handler,android.net.http.SslError error){handler.cancel();}
            @Override public boolean onRenderProcessGone(WebView v,RenderProcessGoneDetail reason){
                root.removeView(v);v.destroy();page=null;failure();return true;
            }
        });
        if(!web)page.setDownloadListener((url,ua,disposition,mime,size)->toast("请从文件清单选择导出。"));
        root.addView(page,new LinearLayout.LayoutParams(-1,0,1));
        if(web)page.loadUrl("https://"+host+"/");
        else{
            String markup="<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"+
                    "<body style='display:grid;place-content:center;min-height:86vh;background:#112a23'>"+
                    "<"+type+" style='max-width:94vw;max-height:80vh' controls src='/media'></"+type+">";
            page.loadDataWithBaseURL("https://"+host+"/",markup,"text/html","UTF-8",null);
        }
    }
    private boolean ours(Uri url){
        return "https".equals(url.getScheme())&&host.equals(url.getEncodedAuthority());
    }
    private WebResourceResponse blocked(){
        return new WebResourceResponse("text/plain","UTF-8",403,"Forbidden",Collections.emptyMap(),new ByteArrayInputStream(new byte[0]));
    }
    private WebResourceResponse local(WebResourceRequest r) throws Exception {
        Uri uri=r.getUrl();
        boolean head=r.getMethod().equals("HEAD");
        if(!ours(uri)||!head&&!r.getMethod().equals("GET"))return blocked();
        String range=null;
        for(Map.Entry<String,String> h:r.getRequestHeaders().entrySet()){
            if(h.getKey().equalsIgnoreCase("Range"))range=h.getValue();
            if(h.getKey().equalsIgnoreCase("Service-Worker"))return blocked();
        }
        String path=uri.getPath();
        if(!web&&!"/media".equals(path))return blocked();
        String name=web&&path!=null&&path.length()>1?path.substring(1):entry;
        JSONObject row=rows.get(name);
        if(web&&row==null&&r.isForMainFrame()&&saved.manifest.optBoolean("spa")&&!name.contains(".")){
            name=entry;row=rows.get(entry);
        }
        if(row==null)return blocked();
        File file=saved.checkedFile(row);
        if(!file.isFile()||file.length()!=row.getLong("size"))return blocked();
        OfflineStore.Response resp=OfflineStore.streamResponse(file,mime(name),row.getInt("size"),range);
        String status=resp.status==206?"Partial Content":resp.status==416?"Range Not Satisfiable":"OK";
        resp.headers.put("Content-Security-Policy",CSP);
        resp.headers.put("Referrer-Policy","no-referrer");
        resp.headers.put("Permissions-Policy","camera=(),geolocation=(),microphone="+(web?"(self)":"()"));
        String enc=resp.mime.startsWith("text/")||resp.mime.endsWith("json")?"UTF-8":null;
        if(head)resp.body.close();
        return new WebResourceResponse(resp.mime,enc,resp.status,status,resp.headers,
                head?new ByteArrayInputStream(new byte[0]):resp.body);
    }
    private void showPdf(int number){
        int seq=++pdfSequence;
        ShareStore.WORKER.execute(()->{
            try(ParcelFileDescriptor fd=ParcelFileDescriptor.open(ShareStore.file(saved.directory,rows.get(entry)),ParcelFileDescriptor.MODE_READ_ONLY);
                PdfRenderer pdf=new PdfRenderer(fd);
                PdfRenderer.Page p=pdf.openPage(number)){
                int total=pdf.getPageCount();
                float ratio=Math.min(2f,2000f/Math.max(p.getWidth(),p.getHeight()));
                Bitmap bitmap=Bitmap.createBitmap(Math.max(1,(int)(p.getWidth()*ratio)),Math.max(1,(int)(p.getHeight()*ratio)),Bitmap.Config.ARGB_8888);
                bitmap.eraseColor(Color.WHITE);
                p.render(bitmap,null,null,PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY);
                runOnUiThread(()->{
                    if(isDestroyed()||seq!=pdfSequence)return;
                    if(root.getChildCount()>1)root.removeViews(1,root.getChildCount()-1);
                    ImageView image=new ImageView(this);image.setImageBitmap(bitmap);
                    root.addView(image,new LinearLayout.LayoutParams(-1,0,1));
                    LinearLayout line=new LinearLayout(this);
                    line.setGravity(Gravity.CENTER);root.addView(line);
                    Button prev=action("上一页",false),next=action("下一页",false);
                    prev.setEnabled(number>0);next.setEnabled(number+1<total);
                    prev.setOnClickListener(v->showPdf(number-1));next.setOnClickListener(v->showPdf(number+1));
                    line.addView(prev);line.addView(label("   "+(number+1)+" / "+total+"   ",14,INK));line.addView(next);
                });
            }catch(Exception e){runOnUiThread(this::failure);}
        });
    }
    @Override public void onBackPressed(){
        if(exitFullscreen())return;
        if(page!=null&&page.canGoBack())page.goBack();else finish();
    }
}

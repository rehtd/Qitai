package cn.qitai.hub;

import android.net.Uri;
import android.content.Intent;
import android.content.SharedPreferences;
import java.io.*;
import java.util.*;
import android.os.Bundle;
import android.view.*;
import android.webkit.*;
import android.widget.*;

/** Project pages have their own WebView, with no update hooks or device credentials. */
public final class ProjectActivity extends Screen {
    private OfflineStore.Snapshot snapshot;
    private volatile ProjectRoutes routes;

    private Uri initialUrl() throws IOException {
        String id=getIntent().getStringExtra("offline");
        if(id==null)return getIntent().getData();
        SharedPreferences prefs=HubApi.prefs(this);
        String base=HubApi.origin(prefs.getString("base",""));
        String host=prefs.getString("offlineHost."+id,Uri.parse(base).getHost());
        snapshot=OfflineSync.get(this).store.open(id);
        // Same origin as the original project preserves its WebView storage.
        String origin=HubApi.origin(host+":"+snapshot.port);
        return Uri.parse(origin+"/").buildUpon().encodedFragment(getIntent().getStringExtra("anchor")).build();
    }

    private WebResourceResponse blocked(){
        return new WebResourceResponse("text/plain","UTF-8",403,"Forbidden",Collections.emptyMap(),
                new ByteArrayInputStream(new byte[0]));
    }

    private WebResourceResponse local(Uri origin,WebResourceRequest request){
        Uri dest=request.getUrl();
        boolean head="HEAD".equals(request.getMethod());
        if(!origin.getScheme().equals(dest.getScheme()) ||
                !origin.getEncodedAuthority().equals(dest.getEncodedAuthority()) ||
                (!head && !"GET".equals(request.getMethod())))return blocked();
        try {
            if ("/__qitai_sync.js".equals(dest.getEncodedPath())) {
                Map<String,String> headers=new HashMap<>();
                headers.put("Cache-Control","no-store");
                headers.put("X-Content-Type-Options","nosniff");
                return new WebResourceResponse("text/javascript","UTF-8",200,"OK",headers,
                        head ? new ByteArrayInputStream(new byte[0]) : getAssets().open("qitai-sync.js"));
            }
            String range=null;
            for(Map.Entry<String,String> header:request.getRequestHeaders().entrySet()){
                if(header.getKey().equalsIgnoreCase("Range"))range=header.getValue();
            }
            OfflineStore.Response res=snapshot.request(dest.getPath(),range);
            if(head)res.body.close();
            String status=res.status==206?"Partial Content":res.status==416?"Range Not Satisfiable":
                    res.status==404?"Not Found":"OK";
            String mime=res.mime;
            String encoding=mime.startsWith("text/") || mime.endsWith("json") || mime.endsWith("+xml")?"UTF-8":null;
            res.headers.put("Content-Security-Policy","default-src 'self' data: blob:; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:; style-src 'self' 'unsafe-inline'; form-action 'none'; object-src 'none'; base-uri 'self'");
            return new WebResourceResponse(mime,encoding,res.status,status,res.headers,
                    head ? new ByteArrayInputStream(new byte[0]) : res.body);
        } catch(IOException | IllegalArgumentException problem) {return blocked();}
    }

    @Override protected void onCreate(Bundle saved){
        super.onCreate(saved);
        final Uri uri;
        try{uri=initialUrl();}
        catch(IOException invalid){toast("没有可用的离线副本，请重新下载。");finish();return;}
        if(uri==null || !"http".equals(uri.getScheme())){finish();return;}
        initLayout();
        LinearLayout bar=new LinearLayout(this);
        bar.setBackgroundColor(BG);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        TextView back=label("  ‹  栖台  ",17,TEAL);
        back.setOnClickListener(v->finish());
        bar.addView(back,new LinearLayout.LayoutParams(-2,dp(46)));
        TextView title=label("正在打开…",14,INK);
        title.setSingleLine();
        title.setEllipsize(android.text.TextUtils.TruncateAt.END);
        bar.addView(title,new LinearLayout.LayoutParams(0,dp(46),1));
        TextView refresh=label("  刷新  ",14,TEAL);
        refresh.setOnClickListener(v->page.reload());
        bar.addView(refresh,new LinearLayout.LayoutParams(-2,dp(46)));
        projectControls(bar);
        root.addView(bar);
        ProgressBar progress=new ProgressBar(this,null,android.R.attr.progressBarStyleHorizontal);
        progress.setIndeterminate(true);
        root.addView(progress,new LinearLayout.LayoutParams(-1,dp(3)));
        createPage();
        if(snapshot!=null){
            page.getSettings().setCacheMode(WebSettings.LOAD_NO_CACHE);
            page.getSettings().setBlockNetworkLoads(true);
        }
        page.getSettings().setBuiltInZoomControls(true);
        page.getSettings().setDisplayZoomControls(false);
        page.getSettings().setUseWideViewPort(true);
        page.getSettings().setLoadWithOverviewMode(true);
        final String source=uri.getScheme()+"://"+uri.getEncodedAuthority();
        downloads=new ProjectDownloads(this, origin -> {
            ProjectRoutes router=routes;
            return router==null ? source.equals(origin) : router.ownsOrigin(origin);
        });
        page.setWebViewClient(new WebViewClient(){
            private boolean failed, opened;
            @Override public void onPageStarted(WebView view,String url,android.graphics.Bitmap icon){
                failed=false;
                if(downloads!=null)downloads.reset();
            }
            @Override public WebResourceResponse shouldInterceptRequest(WebView view,WebResourceRequest req){
                ProjectRoutes router=routes;
                if(router!=null && !router.allow(req.getUrl())){
                    if(req.isForMainFrame())view.post(()->router.failed(req.getUrl()));
                    return blocked();
                }
                return snapshot==null?null:local(uri,req);
            }
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req){
                if(!req.isForMainFrame())return false;
                Uri dest=req.getUrl();
                if(snapshot!=null){
                    if(!"http".equals(dest.getScheme()) || !uri.getEncodedAuthority().equals(dest.getEncodedAuthority())){
                        toast("离线模式不加载外部网址。");return true;
                    }
                    String target=snapshot.link(dest.getPath());
                    if(target==null)return false;
                    try {
                        if(OfflineSync.get(ProjectActivity.this).installed(target)){
                            startActivity(new Intent(ProjectActivity.this,ProjectActivity.class)
                                .putExtra("offline",target).putExtra("anchor",dest.getEncodedFragment()));
                        }else toast("请先下载关联项目。");
                    } catch(IOException error){toast("关联项目暂时不可用。");}
                    return true;
                }
                ProjectRoutes router=routes;
                String host=router==null?uri.getHost():router.host();
                String manager=router==null?getIntent().getStringExtra("manager"):router.manager();
                if("http".equals(dest.getScheme()) && host.equals(dest.getHost())
                        && dest.getPort()>1023 && dest.getUserInfo()==null
                        && !dest.getAuthority().equals(manager)) return false;
                if(req.hasGesture()) external(dest);
                return true;
            }
            @Override public void onPageFinished(WebView view,String url){
                if(!failed && !opened && url!=null && url.startsWith("http://")
                        && !"/__qitai_enter".equals(Uri.parse(url).getPath())){
                    opened=true;
                    Feedback.record(ProjectActivity.this,"open");
                }
                if(downloads!=null)downloads.ready(url);
                String name=view.getTitle();
                progress.setVisibility(View.GONE);
                if(snapshot!=null){title.setText("离线 · "+snapshot.name);return;}
                title.setText(name==null||name.startsWith("http")||name.equals(uri.getAuthority())?"项目":name);
            }
            @Override public void onReceivedHttpError(WebView view,WebResourceRequest req,WebResourceResponse res){
                if(req.isForMainFrame())failed=true;
                if(routes!=null && req.isForMainFrame() && res.getStatusCode()==401
                        && "/__qitai_enter".equals(req.getUrl().getPath()))routes.failed(req.getUrl());
            }
            @Override public void onReceivedError(WebView view, WebResourceRequest req,WebResourceError err){
                if(req.isForMainFrame()){
                    failed=true;
                    progress.setVisibility(View.GONE);
                    if(routes!=null){routes.failed(req.getUrl());return;}
                    toast(snapshot!=null?"离线文件暂时不可用，请重新同步。":"项目未连接，请返回栖台重新打开。");
                }
            }
        });
        if(snapshot==null && uri.getQueryParameter("project")!=null){
            try{routes=new ProjectRoutes(this,page,title,refresh,getIntent().getStringExtra("manager"),uri);}
            catch(IOException invalid){toast("项目入口无效，请返回栖台重新打开。");finish();return;}
        }else page.loadUrl(uri.toString());
        // Do not repeat submissions or automatically refresh a page with unsaved work.
        progress.postDelayed(()->{
            if(page!=null && progress.getVisibility()==View.VISIBLE && !isFinishing()){
                title.setText("加载较慢，点右侧重试");
                refresh.setText("  重试  ");
                if(routes==null)refresh.setOnClickListener(v->{
                    title.setText("正在打开…");
                    refresh.setText("  刷新  ");
                    page.reload();
                });
            }
        },10000);
    }

    @Override protected void onDestroy(){
        if(routes!=null)routes.close();
        super.onDestroy();
        if(snapshot!=null)snapshot.close();
    }
    @Override public void onBackPressed(){
        if(exitFullscreen())return;
        if(page!=null && page.canGoBack())page.goBack();else finish();
    }
    @Override protected void onPause(){if(routes!=null)routes.pause();if(page!=null)page.onPause();super.onPause();}
    @Override protected void onResume(){super.onResume();if(page!=null)page.onResume();if(routes!=null)routes.resume();}
}

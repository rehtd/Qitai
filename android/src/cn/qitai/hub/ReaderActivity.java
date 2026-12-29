package cn.qitai.hub;

import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.pdf.PdfRenderer;
import android.net.Uri;
import android.os.Bundle;
import android.os.ParcelFileDescriptor;
import android.view.*;
import android.webkit.*;
import android.widget.*;
import java.io.*;
import java.net.*;
import java.util.Collections;
import java.util.concurrent.*;

/** Separate reader with no manager bridge, local file permissions or device credentials. */
public final class ReaderActivity extends Screen {
    private TextView heading;
    private ImageView image;
    private Button previous,next;
    private volatile boolean closed;
    private volatile HttpURLConnection current;
    private final ExecutorService io=Executors.newSingleThreadExecutor();
    private PdfRenderer pdf;
    private File temp;
    private int number;
    private Bitmap rendered;

    @Override protected void onCreate(Bundle saved){
        super.onCreate(saved);
        initLayout();
        LinearLayout toolbar=new LinearLayout(this);
        toolbar.setGravity(Gravity.CENTER_VERTICAL);
        toolbar.setPadding(dp(8),dp(4),dp(8),dp(4));
        Button close=action("关闭",false);
        close.setOnClickListener(v->finish());
        toolbar.addView(close);
        heading=label("正在打开…",15,INK);
        heading.setMaxLines(2);
        heading.setPadding(dp(12),0,dp(6),0);
        toolbar.addView(heading,new LinearLayout.LayoutParams(0,-2,1));
        root.addView(toolbar);
        Uri request=getIntent().getData();
        if(request==null){finish();return;}
        String url=request.getQueryParameter("url");
        if("pdf".equals(request.getQueryParameter("type"))){
            document(request.getQueryParameter("sha256"),url,saved==null?0:saved.getInt("page"));
        }else if(safe(url))web(url);
        else heading.setText("仅支持有效的 HTTPS 网址。");
    }

    private static boolean safe(String url){
        try{
            if(url==null || url.length()>8192)return false;
            URI uri=new URI(url);
            return "https".equalsIgnoreCase(uri.getScheme()) && uri.getHost()!=null &&
                    uri.getUserInfo()==null && uri.getPort()!=0 && uri.getPort()<=65535;
        }catch(Exception invalid){return false;}
    }

    private void web(String url){
        createPage();
        WebSettings options=page.getSettings();
        options.setJavaScriptEnabled(false);
        options.setDomStorageEnabled(false);
        options.setBuiltInZoomControls(true);
        options.setDisplayZoomControls(false);
        options.setCacheMode(WebSettings.LOAD_NO_CACHE);
        page.setWebChromeClient(null);
        android.webkit.CookieManager.getInstance().setAcceptThirdPartyCookies(page,false);
        page.setWebViewClient(new WebViewClient(){
            @Override public boolean shouldOverrideUrlLoading(WebView view,WebResourceRequest req){
                return !safe(req.getUrl().toString());
            }
            @Override public WebResourceResponse shouldInterceptRequest(WebView view,WebResourceRequest req){
                if("GET".equals(req.getMethod()) && safe(req.getUrl().toString()))return null;
                return new WebResourceResponse("text/plain","UTF-8",403,"Forbidden",
                        Collections.emptyMap(),new ByteArrayInputStream(new byte[0]));
            }
            @Override public void onPageStarted(WebView view,String address,Bitmap favicon){
                if(!safe(address)){view.stopLoading();return;}
                heading.setText(Uri.parse(address).getHost());
            }
            @Override public void onReceivedError(WebView view,WebResourceRequest req,WebResourceError error){
                if(req.isForMainFrame())heading.setText("网页暂时无法读取");
            }
        });
        page.loadUrl(url);
    }

    private void document(String hash,String url,int initial){
        image=new ImageView(this);
        image.setBackgroundColor(Color.WHITE);
        image.setScaleType(ImageView.ScaleType.FIT_CENTER);
        root.addView(image,new LinearLayout.LayoutParams(-1,0,1));
        LinearLayout controls=new LinearLayout(this);
        previous=action("上一页",false);
        next=action("下一页",false);
        previous.setEnabled(false);
        next.setEnabled(false);
        previous.setOnClickListener(v->turn(number-1));
        next.setOnClickListener(v->turn(number+1));
        controls.addView(previous,new LinearLayout.LayoutParams(0,-2,1));
        controls.addView(next,new LinearLayout.LayoutParams(0,-2,1));
        root.addView(controls);
        io.execute(()->{
            try{
                File source;
                if(hash!=null){
                    InboxStore.Attachment file=new Messages(this).find(hash);
                    if(file==null || !file.mime.equals("application/pdf"))throw new FileNotFoundException();
                    source=file.file;
                }else{
                    temp=File.createTempFile("reader-",".pdf",getCacheDir());
                    fetchPdf(url,temp);
                    source=temp;
                }
                ParcelFileDescriptor descriptor=ParcelFileDescriptor.open(source,ParcelFileDescriptor.MODE_READ_ONLY);
                try{pdf=new PdfRenderer(descriptor);}
                catch(Exception error){descriptor.close();throw error;}
                int count=pdf.getPageCount();
                if(count<1)throw new IOException();
                runOnUiThread(()->{if(!closed)turn(Math.min(count-1,initial));});
            }catch(Exception error){
                runOnUiThread(()->heading.setText(hash==null?"无法读取 PDF，请检查地址及网络。":"附件未就绪或无法读取，请同步后重试。"));
            }
        });
    }

    private void fetchPdf(String url,File destination) throws Exception {
        for(int i=0;i<4 && !closed;i++){
            if(!safe(url))throw new IOException();
            HttpURLConnection conn=(HttpURLConnection)new URL(url).openConnection();
            current=conn;
            try{
                conn.setInstanceFollowRedirects(false);
                conn.setUseCaches(false);
                conn.setConnectTimeout(6000);
                conn.setReadTimeout(15000);
                conn.setRequestProperty("Accept","application/pdf");
                int status=conn.getResponseCode();
                if(status==301 || status==302 || status==303 || status==307 || status==308){
                    url=new URI(url).resolve(conn.getHeaderField("Location")).toString();
                    continue;
                }
                if(status!=200 || conn.getContentLengthLong()>InboxStore.FILE_LIMIT)throw new IOException();
                try(InputStream input=conn.getInputStream(); OutputStream out=new FileOutputStream(destination)){
                    byte[] block=new byte[16384];
                    int size=0,n;
                    while((n=input.read(block))!=-1){
                        if(closed || n>InboxStore.FILE_LIMIT-size)throw new IOException();
                        out.write(block,0,n);
                        size+=n;
                    }
                }
                return;
            }finally{current=null;conn.disconnect();}
        }
        throw new IOException();
    }

    private void turn(int target){
        next.setEnabled(false);
        previous.setEnabled(false);
        heading.setText("正在加载第 "+(target+1)+" 页…");
        io.execute(()->{
            try(PdfRenderer.Page p=pdf.openPage(target)){
                int total=pdf.getPageCount();
                int width=p.getWidth(),height=p.getHeight();
                if(width<1 || height<1)throw new IOException();
                double scale=2000d/Math.max(width,height);
                Bitmap bitmap=Bitmap.createBitmap(Math.max(1,(int)(width*scale)),
                        Math.max(1,(int)(height*scale)),Bitmap.Config.ARGB_8888);
                bitmap.eraseColor(Color.WHITE);
                p.render(bitmap,null,null,PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY);
                runOnUiThread(()->{
                    if(closed){bitmap.recycle();return;}
                    Bitmap old=rendered;
                    image.setImageBitmap(bitmap);
                    rendered=bitmap;
                    if(old!=null)old.recycle();
                    number=target;
                    heading.setText("PDF  ·  "+(number+1)+" / "+total);
                    previous.setEnabled(number>0);
                    next.setEnabled(number+1<total);
                });
            }catch(Exception invalid){runOnUiThread(()->heading.setText("本页无法读取。"));}
        });
    }

    @Override protected void onSaveInstanceState(Bundle state){
        state.putInt("page",number);
        super.onSaveInstanceState(state);
    }

    @Override public void onBackPressed(){
        if(page!=null && page.canGoBack())page.goBack();
        else finish();
    }

    @Override protected void onDestroy(){
        closed=true;
        HttpURLConnection conn=current;
        if(conn!=null)new Thread(conn::disconnect).start();
        io.execute(()->{
            if(pdf!=null)pdf.close();
            if(temp!=null)temp.delete();
        });
        io.shutdown();
        super.onDestroy();
    }
}

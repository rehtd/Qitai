package cn.qitai.hub;

import android.app.Activity;
import android.content.*;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Build;
import android.view.*;
import android.webkit.*;
import android.widget.*;
import java.util.Locale;

abstract class Screen extends Activity {
    static final int TEAL=0xff087866;
    static final int BG=0xfff8f9fa;
    static final int INK=0xff1f2928;
    static final int GRAY=0xff61716c;
    ProjectDownloads downloads;
    private LinearLayout projectBar;
    private TextView rotate;
    private boolean fullscreen;

    void projectControls(LinearLayout bar) {
        projectBar=bar;
        rotate=label("",14,TEAL);
        rotate.setGravity(Gravity.CENTER);
        rotate.setOnClickListener(v -> rotate(landscape()
                ? android.content.pm.ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT
                : android.content.pm.ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE));
        rotate.setOnLongClickListener(v -> {
            rotate(android.content.pm.ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED);
            toast("方向已跟随系统。");
            return true;
        });
        updateRotation();
        bar.addView(rotate,new LinearLayout.LayoutParams(dp(54),dp(48)));
        TextView full=label("全屏",14,TEAL);
        full.setGravity(Gravity.CENTER);
        full.setOnClickListener(v->{
            fullscreen=true;
            displayMode();
            toast("按返回键退出全屏。");
        });
        bar.addView(full,new LinearLayout.LayoutParams(dp(54),dp(48)));
    }

    private boolean landscape() {
        return getResources().getConfiguration().orientation ==
                android.content.res.Configuration.ORIENTATION_LANDSCAPE;
    }

    private void rotate(int orientation) {
        try {
            setRequestedOrientation(orientation);
            if (orientation != android.content.pm.ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED)
                toast("长按方向按钮恢复跟随系统。");
        } catch (IllegalStateException unavailable) { toast("当前窗口不支持旋转。"); }
    }

    private void updateRotation() {
        if (rotate != null) {
            rotate.setText(landscape()?"竖屏":"横屏");
            rotate.setTooltipText("长按恢复跟随系统");
        }
    }

    @Override public void onConfigurationChanged(android.content.res.Configuration config) {
        super.onConfigurationChanged(config);
        updateRotation();
        if (fullscreen) displayMode();
    }

    @Override public void onWindowFocusChanged(boolean focused) {
        super.onWindowFocusChanged(focused);
        if (focused && fullscreen) displayMode();
    }

    private void displayMode() {
        projectBar.setVisibility(fullscreen ? View.GONE : View.VISIBLE);
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController bars=getWindow().getInsetsController();
            if (bars==null) return;
            bars.setSystemBarsBehavior(WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
            if (fullscreen) bars.hide(WindowInsets.Type.systemBars());
            else bars.show(WindowInsets.Type.systemBars());
        } else {
            getWindow().getDecorView().setSystemUiVisibility(fullscreen
                    ? View.SYSTEM_UI_FLAG_FULLSCREEN | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION
                        | View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY
                    : View.SYSTEM_UI_FLAG_VISIBLE);
        }
    }

    boolean exitFullscreen() {
        if (!fullscreen) return false;
        fullscreen=false;
        displayMode();
        return true;
    }

    WebView page;
    LinearLayout root;
    ValueCallback<Uri[]> selection;
    int dp(int n){return Math.round(getResources().getDisplayMetrics().density*n);}

    void initLayout(){
        root=new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(getColor(R.color.surface));
        if(Build.VERSION.SDK_INT>=30) {
            getWindow().setDecorFitsSystemWindows(false);
            root.setOnApplyWindowInsetsListener((v, insets)->{
                android.graphics.Insets bars=insets.getInsets(WindowInsets.Type.systemBars()|WindowInsets.Type.displayCutout()|WindowInsets.Type.ime());
                v.setPadding(bars.left,bars.top,bars.right,bars.bottom);
                return WindowInsets.CONSUMED;
            });
        }
        setContentView(root);
    }

    void clear(){
        if(downloads!=null){downloads.close();downloads=null;}
        if(selection!=null) {selection.onReceiveValue(null); selection=null;}
        root.removeAllViews();
        if(page!=null){page.stopLoading();page.destroy();page=null;}
    }

    TextView label(String value,int size,int color){
        TextView text=new TextView(this);
        text.setText(value);text.setTextSize(size);text.setTextColor(color);
        text.setLineSpacing(dp(2),1);text.setGravity(Gravity.CENTER_VERTICAL);
        return text;
    }
    GradientDrawable box(int fill,int border,int radius){
        GradientDrawable bg=new GradientDrawable();
        bg.setColor(fill);bg.setCornerRadius(dp(radius));bg.setStroke(dp(1),border);
        return bg;
    }
    Button action(String value,boolean main){
        Button b=new Button(this);
        b.setText(value);b.setTextSize(16);b.setTextColor(main?Color.WHITE:TEAL);
        b.setBackground(box(main?TEAL:Color.WHITE,main?TEAL:0xffd1e2dd,14));
        b.setMinHeight(dp(50));b.setElevation(0);
        return b;
    }
    void toast(String value){Toast.makeText(this,value,Toast.LENGTH_SHORT).show();}
    void external(Uri uri){
        if(!"http".equals(uri.getScheme())&&!"https".equals(uri.getScheme()))return;
        try{startActivity(new Intent(Intent.ACTION_VIEW,uri).addCategory(Intent.CATEGORY_BROWSABLE));}
        catch(ActivityNotFoundException ex){toast("找不到可打开链接的浏览器。");}
    }

    void createPage(){
        page=new WebView(this);
        page.setBackgroundColor(getColor(R.color.surface));
        WebSettings settings=page.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setGeolocationEnabled(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setJavaScriptCanOpenWindowsAutomatically(false);
        settings.setSaveFormData(false);
        page.setWebChromeClient(new WebChromeClient(){
            @Override public boolean onShowFileChooser(WebView view,ValueCallback<Uri[]> result,FileChooserParams params) {
                if(selection!=null)selection.onReceiveValue(null);
                selection=result;
                Intent i=new Intent(Intent.ACTION_OPEN_DOCUMENT);
                i.addCategory(Intent.CATEGORY_OPENABLE);
                String[] accept=params.getAcceptTypes();
                i.setType(accept.length==1 && accept[0].contains("/")? accept[0]:"*/*");
                try{startActivityForResult(i,25);}
                catch(ActivityNotFoundException err){selection=null;result.onReceiveValue(null);toast("请安装系统文件选择器。");}
                return true;
            }
        });
        root.addView(page,new LinearLayout.LayoutParams(-1,0,1));
    }

    @Override protected void onActivityResult(int requestCode,int code,Intent data){
        super.onActivityResult(requestCode,code,data);
        if(downloads!=null)downloads.result(requestCode,code,data);
        if(requestCode==25 && selection!=null){
            Uri file=(code==RESULT_OK && data!=null)?data.getData():null;
            selection.onReceiveValue(file!=null && "content".equals(file.getScheme())?new Uri[]{file}:null);
            selection=null;
        }
    }

    @Override protected void onDestroy(){if(root!=null)clear();super.onDestroy();}
}

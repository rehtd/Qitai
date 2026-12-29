package cn.qitai.hub;

import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicLong;
import java.util.regex.*;
import org.json.*;
import static cn.qitai.hub.ShareProtocol.*;

/** Temporary, read-only v1 origin. Requests are addressed by hash and row number only. */
final class DirectServer implements Closeable {
    final Nearby.Lan lan;
    final String work=DirectOffer.work(),secret=DirectOffer.random(32);
    final KeyPair identity;
    final String pin=String.format(Locale.ROOT,"%08d",DirectOffer.RANDOM.nextInt(100000000));
    final long expires,deadline;
    final int slots;
    final String password;
    private final Set<String> sessions=ConcurrentHashMap.newKeySet();
    private final Set<Socket> active=ConcurrentHashMap.newKeySet();
    private final ThreadPoolExecutor workers=new ThreadPoolExecutor(0,6,15,TimeUnit.SECONDS,new SynchronousQueue<>());
    private final ServerSocket listener=new ServerSocket();
    private final Semaphore readers=new Semaphore(6,true);
    private volatile DatagramSocket discovery;
    private int attempts;
    private long reset;
    volatile DirectOffer offer;
    final AtomicLong sent=new AtomicLong(),resumed=new AtomicLong();
    final String host,link;
    volatile boolean closed;
    volatile String reason="已停止分享";
    int visits(){return sessions.size();}
    boolean visible(){return discovery!=null&&!discovery.isClosed();}

    DirectServer(Nearby.Lan lan,DirectOffer source,int minutes,int slots,String pass,boolean visible) throws Exception {
        this.lan=lan;this.slots=slots;password=pass;
        valid(minutes>=1&&minutes<=240&&slots>0&&slots<=100);
        require(lan.present(),"此网络已断开，请重新选择。");
        expires=now()+60L*minutes;
        deadline=System.nanoTime()+60_000_000_000L*minutes;
        offer=source;
        identity=DirectOffer.identity();
        source.sign(identity,work,1,source.title,source.web);
        try{
            listener.bind(new InetSocketAddress(lan.address,0),12);
            listener.setSoTimeout(1200);
            host=lan.ip+":"+listener.getLocalPort();
            link="http://"+host+"/s/"+work+"#"+secret;
            if(visible)advertise();
            new Thread(this::accept,"qitai-direct").start();
        }catch(Exception e){listener.close();throw e;}
    }
    void replace(DirectOffer next) throws Exception {
        DirectOffer prior=offer;
        require(next.web==prior.web,"更新时需保持原有项目类型。");
        next.sign(identity,work,prior.revision+1,prior.title,next.web);
        require(readers.tryAcquire(6,2,TimeUnit.SECONDS),"对方正在下载，请稍后再发布。");
        try{
            require(!closed&&offer==prior,"会话已变化。");
            offer=next;prior.close();
        }finally{readers.release(6);}
    }
    private boolean validTime(){return !closed&&now()<expires&&System.nanoTime()<deadline;}
    static long now(){return System.currentTimeMillis()/1000;}
    private void advertise(){
        try{
            final DatagramSocket udp=new DatagramSocket(Nearby.PORT);
            discovery=udp;
            new Thread(()->{
                try{Nearby.announce(udp,lan,work,listener.getLocalPort());}
                catch(Exception ignored){}finally{udp.close();}
            },"qitai-nearby").start();
        }catch(Exception busy){discovery=null;}
    }
    void hide(){if(discovery!=null)discovery.close();}
    private void accept(){
        long check=0;
        try{
            while(validTime()){
                if(System.nanoTime()>check){
                    if(!lan.present()){reason="网络已变化，直传已关闭";return;}
                    check=System.nanoTime()+2_000_000_000L;
                }
                Socket peer;
                try{peer=listener.accept();}catch(SocketTimeoutException wait){continue;}
                if(!validTime()||!lan.accepts(peer.getInetAddress())){peer.close();continue;}
                active.add(peer);
                try{workers.execute(()->serve(peer));}
                catch(RejectedExecutionException busy){active.remove(peer);peer.close();}
            }
            if(!closed)reason="已到期，链接已失效";
        }catch(Exception failed){if(!closed)reason="网络不可用，直传已关闭";}
        finally{close();}
    }
    @Override public synchronized void close(){
        if(closed)return;
        closed=true;hide();
        try{listener.close();}catch(IOException ignored){}
        for(Socket s:active)try{s.close();}catch(IOException ignored){}
        workers.shutdownNow();sessions.clear();
        new Thread(()->{
            readers.acquireUninterruptibly(6);
            try{offer.close();}finally{readers.release(6);}
        },"qitai-direct-clear").start();
    }
    private static String line(InputStream in,int limit) throws IOException {
        StringBuilder b=new StringBuilder();
        while(b.length()<limit){
            int ch=in.read();
            if(ch==13&&in.read()==10)return b.toString();
            if(ch<32||ch>126)throw new IOException();
            b.append((char)ch);
        }
        throw new IOException();
    }
    private static void header(OutputStream out,int status,String type,long length,String extra) throws IOException {
        String line="HTTP/1.1 "+status+(status==200?" OK":status==206?" Partial Content":" Error")+
            "\r\nConnection: close\r\nCache-Control: private, no-store\r\nContent-Type: "+type+
            "\r\nX-Content-Type-Options: nosniff\r\nContent-Security-Policy: default-src 'none'; sandbox\r\nContent-Length: "+
            length+"\r\n"+extra+"\r\n";
        out.write(line.getBytes(StandardCharsets.US_ASCII));
    }
    private static void json(OutputStream out,int status,JSONObject data) throws IOException {
        byte[] bytes=data.toString().getBytes(StandardCharsets.UTF_8);
        header(out,status,"application/json",bytes.length,"");out.write(bytes);
    }
    private static void reject(OutputStream out,int code) throws Exception {
        json(out,code,new JSONObject().put("error",code==400?"取件码、密码、链接或名额无效。":"请检查来源与版本。"));
    }
    private synchronized void claim(OutputStream out,boolean nearby,String session,JSONObject data) throws Exception {
        long tick=System.nanoTime();
        if(tick>=reset){reset=tick+60_000_000_000L;attempts=0;}
        if(attempts>=8){reject(out,429);return;}
        attempts++;
        JSONObject answer=new JSONObject();
        if(nearby){
            if(!visible()||!pin.equals(data.optString("pin"))){reject(out,400);return;}
            answer.put("secret",secret);
        }else{
            if(!secret.equals(data.optString("secret"))){reject(out,400);return;}
            if(!sessions.contains(session)){
                if(sessions.size()>=slots||!password.equals(data.optString("password",""))){reject(out,400);return;}
                session=DirectOffer.random(32);sessions.add(session);
            }
            answer.put("session",session);
        }
        attempts--;json(out,200,answer);
    }
    private void serve(Socket peer){
        try(Socket owned=peer){
            peer.setSoTimeout(6000);
            BufferedInputStream in=new BufferedInputStream(peer.getInputStream());
            OutputStream out=peer.getOutputStream();
            String[] request=line(in,512).split(" ");
            if(request.length!=3||!request[2].equals("HTTP/1.1"))return;
            Map<String,String> headers=new HashMap<>();
            int size=0;
            long until=System.nanoTime()+8_000_000_000L;
            while(true){
                String row=line(in,4096);
                if(row.isEmpty())break;
                int pos=row.indexOf(':');
                if(pos<1||headers.size()>48||(size+=row.length())>16384||System.nanoTime()>until)return;
                String key=row.substring(0,pos).toLowerCase(Locale.ROOT);
                if(!key.matches("[a-z0-9-]+")||headers.put(key,row.substring(pos+1).trim())!=null)return;
            }
            if(!validTime()||!host.equals(headers.get("host"))||headers.containsKey("origin")||
                    headers.containsKey("transfer-encoding")||headers.containsKey("content-encoding")){
                reject(out,403);return;
            }
            String path=request[1],root="/s/"+work;
            if("GET".equals(request[0])&&path.equals(root)){
                byte[] msg="请复制完整链接（含 # 后内容），打开栖台确认导入。也可以在栖台里查找附近设备。".getBytes(StandardCharsets.UTF_8);
                header(out,200,"text/plain; charset=utf-8",msg.length,"");out.write(msg);return;
            }
            if(!"1".equals(headers.get("x-qitai-share"))||!path.startsWith(root+"/")){reject(out,403);return;}
            String action=path.substring(root.length()+1);
            String auth=headers.get("authorization");
            String session=auth!=null&&auth.startsWith("Bearer ")?auth.substring(7):"";
            if(request[0].equals("POST")&&(action.equals("enter")||action.equals("nearby"))){
                if(!headers.getOrDefault("content-type","").toLowerCase(Locale.ROOT).startsWith("application/json"))return;
                int n=Integer.parseInt(headers.get("content-length"));
                if(n<2||n>2048)return;
                byte[] body=new byte[n];new DataInputStream(in).readFully(body);
                JSONObject data=new JSONObject(new String(body,StandardCharsets.UTF_8));
                if(validTime())claim(out,action.equals("nearby"),session,data);
                return;
            }
            if(!request[0].equals("GET")||!sessions.contains(session)){reject(out,401);return;}
            readers.acquire();
            try{if(validTime())read(action,headers.get("range"),out);}
            finally{readers.release();}
        }catch(Exception ignored){}finally{active.remove(peer);}
    }
    private void read(String action,String range,OutputStream out) throws Exception {
        DirectOffer item=offer;
        if(action.matches("info(\\?known=[0-9a-f]{64})?")){
            JSONObject policy=new JSONObject().put("download",true).put("follow",true).put("password",!password.isEmpty())
                    .put("slots",slots).put("expires",expires);
            JSONObject response=new JSONObject().put("hash",item.hash).put("revision",item.revision).put("policy",policy);
            if(!action.equals("info?known="+item.hash))response.put("package",item.pkg);
            json(out,200,response);return;
        }
        Matcher file=Pattern.compile("file/([0-9a-f]{64})/([0-9]{1,4})").matcher(action);
        if(!file.matches()||!file.group(1).equals(item.hash)){reject(out,409);return;}
        int index=Integer.parseInt(file.group(2));
        if(index>=item.rows.length()){reject(out,404);return;}
        long length=item.rows.getJSONObject(index).getLong("size"),offset=0;
        String extra="Accept-Ranges: bytes\r\n";
        if(range!=null){
            if(!range.matches("bytes=[0-9]{1,10}-")||
                    (offset=Long.parseLong(range.substring(6,range.length()-1)))>=length){
                header(out,416,"application/octet-stream",0,"Content-Range: bytes */"+length+"\r\n");return;
            }
            extra+="Content-Range: bytes "+offset+"-"+(length-1)+"/"+length+"\r\n";
            resumed.addAndGet(offset);
        }
        try(FileInputStream fileIn=new FileInputStream(new File(item.folder,Integer.toString(index)))){
            fileIn.getChannel().position(offset);
            header(out,range==null?200:206,"application/octet-stream",length-offset,extra);
            byte[] buf=new byte[BUFFER];
            for(int n;validTime()&&(n=fileIn.read(buf))!=-1;){
                out.write(buf,0,n);sent.addAndGet(n);
            }
        }
    }
}

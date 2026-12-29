package cn.qitai.hub;

import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.regex.*;
import static cn.qitai.hub.ShareProtocol.*;

/** Discovery is limited to the chosen interface, independent of the paired computer. */
final class Nearby {
    static final int PORT=39742;
    static final class Lan {
        final String name,ip;
        final InetAddress address,broadcast;
        final int mask;
        Lan(String dev,InterfaceAddress a){
            name=dev;address=a.getAddress();broadcast=a.getBroadcast();ip=address.getHostAddress();
            mask=-1<<(32-a.getNetworkPrefixLength());
        }
        private int bits(InetAddress a){
            int n=0;
            for(byte b:a.getAddress())n=(n<<8)|(b&255);
            return n;
        }
        boolean accepts(InetAddress peer){
            return peer instanceof Inet4Address&&!peer.isLoopbackAddress()&&privateIP(peer.getHostAddress())
                    &&(bits(peer)&mask)==(bits(address)&mask);
        }
        boolean present(){
            try{
                for(Lan s:networks())if(s.ip.equals(ip)&&s.name.equals(name)&&mask==s.mask)return true;
            }catch(Exception ignored){}
            return false;
        }
        @Override public String toString(){return name+"   "+ip;}
    }
    static List<Lan> networks() throws Exception {
        ArrayList<Lan> list=new ArrayList<>();
        for(NetworkInterface net:Collections.list(NetworkInterface.getNetworkInterfaces())){
            String name=net.getName();
            if(!net.isUp()||net.isLoopback()||!name.matches("(wlan|swlan|wifi|eth|ap|softap|bridge|br|rndis|usb|p2p|en|sap|wl)[a-zA-Z0-9_.-]*"))continue;
            for(InterfaceAddress a:net.getInterfaceAddresses()){
                InetAddress ip=a.getAddress();
                if(ip instanceof Inet4Address&&ip.isSiteLocalAddress()&&a.getNetworkPrefixLength()>=8&&a.getNetworkPrefixLength()<=30)
                    list.add(new Lan(name,a));
            }
        }
        Collections.sort(list,Comparator.comparingInt(a->a.name.startsWith("wlan")?0:1));
        return list;
    }
    static void send(DatagramSocket socket,String text,InetAddress to,int port) throws Exception {
        byte[] bytes=text.getBytes(StandardCharsets.US_ASCII);
        socket.send(new DatagramPacket(bytes,bytes.length,to,port));
    }
    static String text(DatagramPacket packet){
        return new String(packet.getData(),0,packet.getLength(),StandardCharsets.US_ASCII);
    }
    static final class Peer {
        final String host,work,base;
        Peer(String ip,int port,String work){
            host=ip+":"+port;this.work=work;base="http://"+host;
        }
        String label(){return host+" · "+work.substring(18);}
    }
    static List<Peer> scan(Lan lan) throws Exception {
        Map<String,Peer> offers=new LinkedHashMap<>();
        String nonce=DirectOffer.work();
        Pattern offer=Pattern.compile("QT22 HERE "+nonce+" ([0-9a-f]{24}) ([1-9][0-9]{3,4})");
        try(DatagramSocket s=new DatagramSocket(new InetSocketAddress(lan.address,0))){
            s.setBroadcast(true);s.setSoTimeout(190);
            for(int round=0;round<3;round++){
                running();
                InetAddress ip=lan.broadcast==null?InetAddress.getByName("255.255.255.255"):lan.broadcast;
                send(s,"QT22 FIND "+nonce,ip,PORT);
                long end=System.nanoTime()+700_000_000L;
                while(System.nanoTime()<end&&offers.size()<32){
                    DatagramPacket p=new DatagramPacket(new byte[256],256);
                    try{s.receive(p);}catch(SocketTimeoutException timeout){continue;}
                    if(!lan.accepts(p.getAddress()))continue;
                    Matcher m=offer.matcher(text(p));
                    if(!m.matches())continue;
                    int port=Integer.parseInt(m.group(2));
                    if(port<1024||port>65535)continue;
                    Peer peer=new Peer(p.getAddress().getHostAddress(),port,m.group(1));
                    offers.put(peer.host+"/"+peer.work,peer);
                }
            }
        }
        return new ArrayList<>(offers.values());
    }
    static void announce(DatagramSocket s,Lan lan,String work,int port) throws Exception {
        Pattern find=Pattern.compile("QT22 FIND ([0-9a-f]{24})");
        long reset=0;
        int sent=0;
        try(DatagramSocket reply=new DatagramSocket(new InetSocketAddress(lan.address,0))){
            while(!s.isClosed()){
                DatagramPacket p=new DatagramPacket(new byte[128],128);
                s.receive(p);
                if(!lan.accepts(p.getAddress())||p.getPort()<1024)continue;
                Matcher m=find.matcher(text(p));
                if(!m.matches())continue;
                long now=System.nanoTime();
                if(now>reset){reset=now+1_000_000_000L;sent=0;}
                if(++sent>24)continue;
                send(reply,"QT22 HERE "+m.group(1)+" "+work+" "+port,p.getAddress(),p.getPort());
            }
        }
    }
}

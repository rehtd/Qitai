package cn.qitai.hub;

import android.content.Context;
import android.net.*;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.*;

/** Only Wi-Fi and Ethernet, one link-local multicast request. A reply is never identity proof. */
final class LanDiscovery {
    private static final int PORT = 47876;

    static List<String> find(Context context) {
        Set<String> addresses = new LinkedHashSet<>();
        ConnectivityManager manager = context.getSystemService(ConnectivityManager.class);
        if (manager == null) return new ArrayList<>();
        int attempts = 0;
        for (Network network : manager.getAllNetworks()) {
            NetworkCapabilities caps = manager.getNetworkCapabilities(network);
            if (caps == null || caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
                    || !(caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)
                    || caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET))) continue;
            LinkProperties link = manager.getLinkProperties(network);
            if (link == null || link.getInterfaceName() == null) continue;
            for (LinkAddress ip : link.getLinkAddresses()) {
                if (!(ip.getAddress() instanceof Inet4Address) || !ip.getAddress().isSiteLocalAddress()
                        || ip.getPrefixLength() < 8 || ip.getPrefixLength() > 30) continue;
                try {
                    query(addresses, network, link.getInterfaceName(), ip);
                } catch (IOException | SecurityException ignored) {
                    // Manual entry stays available if multicast is blocked or the network vanished.
                }
                if (++attempts == 2 || addresses.size() >= 8) return new ArrayList<>(addresses);
                break;
            }
        }
        return new ArrayList<>(addresses);
    }

    private static void query(Set<String> addresses, Network network, String name, LinkAddress ip)
            throws IOException {
        NetworkInterface adapter = NetworkInterface.getByName(name);
        if (adapter == null) return;
        try (MulticastSocket socket = new MulticastSocket(null)) {
            network.bindSocket(socket);
            socket.bind(new InetSocketAddress(ip.getAddress(), 0));
            socket.setNetworkInterface(adapter);
            socket.setTimeToLive(1);
            String nonce = UUID.randomUUID().toString().replace("-", "");
            byte[] query = ("QITAI_DISCOVER_1 " + nonce + "-----").getBytes(StandardCharsets.US_ASCII);
            socket.send(new DatagramPacket(query, query.length, InetAddress.getByName("239.255.87.76"), PORT));
            long deadline = android.os.SystemClock.elapsedRealtime() + 1300;
            byte[] bytes = new byte[96];
            while (addresses.size() < 8) {
                long remaining = deadline - android.os.SystemClock.elapsedRealtime();
                if (remaining <= 0) break;
                socket.setSoTimeout((int)remaining);
                DatagramPacket packet = new DatagramPacket(bytes, bytes.length);
                try { socket.receive(packet); }
                catch (SocketTimeoutException done) { break; }
                if (packet.getPort() != PORT) continue;
                String port = ConnectionHints.reply(new String(bytes, 0, packet.getLength(), StandardCharsets.US_ASCII),
                        nonce, ip.getAddress(), ip.getPrefixLength(), packet.getAddress());
                if (port != null) addresses.add(HubApi.origin(packet.getAddress().getHostAddress() + ":" + port));
            }
        }
    }
}

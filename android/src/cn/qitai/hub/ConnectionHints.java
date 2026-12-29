package cn.qitai.hub;

import java.io.IOException;
import java.net.Inet4Address;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.net.InetAddress;

/** Bounded parsers shared by diagnostics and the JVM tests. */
final class ConnectionHints {
    private ConnectionHints() {}

    private static final Pattern ADDRESS = Pattern.compile(
            "^(?:http://)?([0-9]{1,3})\\.([0-9]{1,3})\\.([0-9]{1,3})\\.([0-9]{1,3})(?::([0-9]{1,5}))?/?$");

    static String origin(String text) throws IOException {
        if (text == null) throw new IOException("请输入电脑地址。");
        Matcher m = ADDRESS.matcher(text.trim());
        if (!m.matches()) throw new IOException("请输入电脑上的数字地址，例如 192.168.1.5:8787");
        int a=Integer.parseInt(m.group(1)), b=Integer.parseInt(m.group(2));
        int c=Integer.parseInt(m.group(3)), d=Integer.parseInt(m.group(4));
        int port=m.group(5)==null ? 8787 : Integer.parseInt(m.group(5));
        if (port<1024 || port>65535 || b>255 || c>255 || d>255 ||
                !(a==10 || (a==192 && b==168) || (a==172 && b>=16 && b<=31) || (a==100 && b>=64 && b<=127))) {
            throw new IOException("请使用电脑显示的局域网或 Tailscale 地址。");
        }
        return "http://"+a+"."+b+"."+c+"."+d+":"+port;
    }

    /** History is a hint. Never trust a stale, malformed or duplicate address. */
    static String alternate(String current, String other) {
        try {
            String candidate = origin(other);
            return candidate.equals(origin(current)) ? "" : candidate;
        } catch (IOException invalid) { return ""; }
    }

    static String reply(String packet, String nonce, InetAddress local, int prefix, InetAddress peer) {
        String expected = "QITAI_HUB_1 " + nonce + " ";
        if (!packet.startsWith(expected) || !(local instanceof Inet4Address) || !local.isSiteLocalAddress()
                || !(peer instanceof Inet4Address) || !peer.isSiteLocalAddress() || peer.equals(local)
                || prefix < 8 || prefix > 30) return null;
        byte[] a = local.getAddress(), b = peer.getAddress();
        boolean zero = true, ones = true;
        for (int i = 0; i < 32; i++) {
            int bit = 1 << (7 - i % 8);
            if (i < prefix) {
                if (((a[i / 8] ^ b[i / 8]) & bit) != 0) return null;
            } else if ((b[i / 8] & bit) != 0) zero = false;
            else ones = false;
        }
        if (zero || ones) return null;
        String port = packet.substring(expected.length());
        if (!port.matches("[1-9][0-9]{3,4}")) return null;
        int value = Integer.parseInt(port);
        return value >= 1024 && value <= 65535 ? port : null;
    }

    static boolean newer(String available, String current) {
        String version = "(?:0|[1-9][0-9]{0,7})(?:\\.(?:0|[1-9][0-9]{0,7})){2}";
        if (!available.matches(version) || !current.matches(version)) return false;
        String[] left = available.split("\\."), right = current.split("\\.");
        for (int i = 0; i < 3; i++) {
            int delta = Integer.parseInt(left[i]) - Integer.parseInt(right[i]);
            if (delta != 0) return delta > 0;
        }
        return false;
    }

    static boolean download(String base, String source, String url, String version) {
        if ("local".equals(source)) return url.equals(base + "/android/Qitai-Universal.apk");
        return "github".equals(source) && url.matches(
                "https://github\\.com/[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}"
                + "/releases/download/v?" + java.util.regex.Pattern.quote(version) + "/Qitai-Universal\\.apk");
    }
}

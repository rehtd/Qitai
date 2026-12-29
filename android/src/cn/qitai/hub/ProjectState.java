package cn.qitai.hub;

import java.io.IOException;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.*;
import java.util.regex.*;

/** Routing confined to one project on one paired computer. Never accepts an external URL. */
final class ProjectState {
    private static final Pattern TICKET = Pattern.compile(
        "ticket=[A-Za-z0-9_-]{32}&project=([a-f0-9]{16})&kind=(service|static)");
    final String origin, manager, id, kind, key;
    final int port;

    private ProjectState(String manager, URI uri, Matcher match, String pin) {
        this.manager = manager;
        origin = "http://" + uri.getRawAuthority();
        port = uri.getPort();
        id = match.group(1);
        kind = match.group(2);
        key = "projectRoute." + hash(pin) + "." + kind + "." + id + "." + port;
    }

    static ProjectState parse(String manager, String link, String pin) throws IOException {
        try {
            String base = ConnectionHints.origin(manager);
            URI uri = URI.create(link);
            Matcher ticket = TICKET.matcher(uri.getRawQuery() == null ? "" : uri.getRawQuery());
            if (pin == null || pin.isEmpty() || !base.equals(manager) ||
                !"http".equals(uri.getScheme()) || uri.getRawUserInfo() != null ||
                !URI.create(base).getHost().equals(uri.getHost()) ||
                !uri.getRawAuthority().equals(uri.getHost() + ":" + uri.getPort()) ||
                uri.getPort() < 1024 || uri.getPort() > 65535 || uri.getPort() == URI.create(base).getPort() ||
                !"/__qitai_enter".equals(uri.getRawPath()) || !ticket.matches()) throw new IOException();
            return new ProjectState(manager,uri,ticket,pin);
        } catch (IllegalArgumentException | NullPointerException bad) {
            throw new IOException("无效的项目入口。",bad);
        }
    }

    boolean matches(ProjectState next) {
        return next != null && key.equals(next.key);
    }

    String previous(String source) {
        try {
            if (!source.equals(origin) && source.equals(ConnectionHints.origin(source))
                    && URI.create(source).getPort() == port) return source;
        } catch (IllegalArgumentException | IOException | NullPointerException invalid) { }
        return "";
    }

    static String hash(String text) {
        try {
            return Base64.getUrlEncoder().withoutPadding().encodeToString(
                MessageDigest.getInstance("SHA-256").digest(text.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException unavailable) {throw new IllegalStateException(unavailable);}
    }

    // If the destination was edited independently, preserve both copies.
    static boolean replaceable(String source, String destination, String empty, String departedHash) {
        return empty.equals(destination) || source.equals(destination) || hash(destination).equals(departedHash);
    }

    // The host proxy scopes service cookies under app_<id>_. Never move the hub's
    // qitai_ grant or an unrelated project's cookies, even on the same IP.
    Map<String,String> cookies(String header) {
        Map<String,String> found = new TreeMap<>();
        if (!"service".equals(kind) || header == null) return found;
        String prefix = "app_" + id + "_";
        for (String pair : header.split(";")) {
            int mark = pair.indexOf('=');
            if (mark < 1) continue;
            String name = pair.substring(0,mark).trim(), value = pair.substring(mark + 1).trim();
            if (name.startsWith(prefix) && name.length() > prefix.length()
                    && name.matches("[A-Za-z0-9_.-]+") && value.matches("[!-~]*"))
                found.put(name,value);
        }
        return found;
    }
}

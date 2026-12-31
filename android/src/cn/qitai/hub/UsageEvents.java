package cn.qitai.hub;

import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.security.SecureRandom;
import org.json.JSONException;
import org.json.JSONObject;

/** Independent opt-in state. No input from pairing, the library or WebView. */
final class UsageEvents {
    private static final long DAY = 86400000L;
    private final JSONObject state;

    UsageEvents(String encoded) {
        JSONObject parsed;
        try { parsed = new JSONObject(encoded); }
        catch (JSONException invalid) { parsed = new JSONObject(); }
        state = parsed;
    }

    // Both endpoints acknowledge with a small JSON object. Keep the retry ID
    // if an intermediary returns a portal page or the response is incomplete.
    static boolean acknowledged(String mime, InputStream input) throws IOException {
        if (mime == null || !"application/json".equalsIgnoreCase(mime.split(";", 2)[0].trim())) return false;
        byte[] bytes = new byte[1025];
        int used = 0;
        while (used < bytes.length) {
            int count = input.read(bytes, used, bytes.length - used);
            if (count < 0) break;
            used += count;
        }
        if (used == bytes.length) return false;
        String body = new String(bytes, 0, used, StandardCharsets.UTF_8);
        return body.matches("\\s*\\{\\s*\"ok\"\\s*:\\s*true\\s*\\}\\s*");
    }

    private static String randomId() {
        byte[] bytes = new byte[16];
        new SecureRandom().nextBytes(bytes);
        String digits = "0123456789abcdef";
        StringBuilder result = new StringBuilder(32);
        for (byte b : bytes) result.append(digits.charAt((b & 255) >>> 4)).append(digits.charAt(b & 15));
        return result.toString();
    }

    private static long day(long now) { return (now + 8 * 3600000L) / DAY; }

    @Override public String toString() { return state.toString(); }
    boolean enabled() { return Boolean.TRUE.equals(state.opt("enabled")); }

    void enable(long now) throws JSONException {
        if (enabled()) return;
        if (pending() != null) throw new IllegalStateException();
        renew(now);
        state.put("enabled", true);
    }

    private void renew(long now) throws JSONException {
        state.put("client", randomId()).put("since", now).put("days", new JSONObject());
    }

    boolean current(String id) { return enabled() && id.equals(state.optString("client")); }

    JSONObject pending() throws JSONException {
        String id = state.optString("forget", "");
        return id.matches("[0-9a-f]{32}") ? new JSONObject().put("client", id) : null;
    }

    void disable(boolean delete) throws JSONException {
        String id = state.optString("client", "");
        if (delete && enabled() && id.matches("[0-9a-f]{32}")) state.put("forget", id);
        state.remove("enabled");
        state.remove("client");
        state.remove("since");
        state.remove("days");
    }

    void clearPending(String id) {
        if (id.equals(state.optString("forget"))) state.remove("forget");
    }

    // One attempt per action per Beijing calendar day, never a delayed event backlog.
    JSONObject reserve(String event, String os, long now) throws JSONException {
        if (!enabled() || !event.matches("launch|return|pair|pair_fail|open|add") || !os.matches("[0-9]{1,3}"))
            return null;
        long since = state.optLong("since", -1);
        if (since < 0 || since > now || now - since >= 30 * DAY ||
                !state.optString("client", "").matches("[0-9a-f]{32}") || state.optJSONObject("days") == null)
            renew(now);
        long today = day(now);
        if ("return".equals(event) && day(state.getLong("since")) >= today) return null;
        JSONObject sent = state.getJSONObject("days");
        if (sent.optLong(event, -1) == today) return null;
        sent.put(event, today);
        return new JSONObject().put("client", state.getString("client")).put("event", event)
                .put("platform", "android").put("version", BuildInfo.SHELL_NAME).put("os", os);
    }
}

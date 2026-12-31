package cn.qitai.hub;

import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;

/** Run with test_bundles.py. No Android device, production data or network. */
public final class UsageEventsTest {
    private static boolean accepted(String mime, String body) throws Exception {
        return UsageEvents.acknowledged(mime, new ByteArrayInputStream(body.getBytes(StandardCharsets.UTF_8)));
    }

    public static void main(String[] args) throws Exception {
        String response = "{\"ok\": true}";
        assert accepted("application/json; charset=utf-8", response);
        assert !accepted("text/html", response);
        assert !accepted("application/json", "<html>retry</html>");
        assert !accepted("application/json", "{\"ok\":\"true\"}");
        assert !accepted("application/json", "{\"ok\":false}");
        assert !accepted("application/json", response + "error");
        assert !accepted("application/json", response + new String(new char[1024]).replace('\0', ' '));
        long day = 86400000L;
        long now = day * 20000 + 16 * 3600000L - 1; // one ms before midnight UTC+8
        UsageEvents state = new UsageEvents("{}");
        assert !state.enabled() && state.reserve("launch","14",now) == null;
        assert "{}".equals(state.toString());
        assert !new UsageEvents("invalid").enabled();
        assert !new UsageEvents("{\"enabled\":\"true\"}").enabled();
        state.enable(now);
        assert state.pending()==null;
        JSONObject launch = state.reserve("launch","14",now);
        String id = launch.getString("client");
        assert id.matches("[a-f0-9]{32}") && launch.length()==5;
        assert launch.getString("platform").equals("android");
        assert launch.getString("version").equals(BuildInfo.SHELL_NAME);
        assert launch.getString("event").equals("launch") && launch.getString("os").equals("14");
        assert state.reserve("return","14",now)==null;
        assert state.reserve("launch","14",now)==null;
        assert state.reserve("other","14",now)==null;
        assert state.reserve("open","14.21-dev",now)==null;
        for (String event : new String[]{"pair","pair_fail","open","add"}) {
            assert state.reserve(event,"14",now).getString("client").equals(id);
            assert state.reserve(event,"14",now)==null;
        }
        state = new UsageEvents(state.toString());
        assert state.reserve("pair","14",now)==null;
        assert state.reserve("return","14",now+1)!=null;
        assert state.reserve("return","14",now+1)==null;
        assert state.reserve("launch","14",now+1)!=null;
        assert state.reserve("launch","14",now+30*day-1).getString("client").equals(id);
        String rotated = state.reserve("launch","14",now+30*day).getString("client");
        assert !rotated.equals(id) && !state.current(id) && state.current(rotated);
        state.disable(true);
        state = new UsageEvents(state.toString());
        assert !state.current(rotated) && !state.enabled() && state.reserve("launch","14",now)==null;
        assert state.pending().length()==1 && state.pending().getString("client").equals(rotated);
        assert !state.toString().contains(id);
        state.clearPending(id);
        assert state.pending()!=null;
        state.clearPending(rotated);
        assert state.pending()==null && "{}".equals(state.toString());
        state.enable(now);
        assert !state.current(rotated) && !state.current(id);
        state.disable(false);
        assert state.pending()==null && "{}".equals(state.toString());
        System.out.println("PASS Android opt-in, minimal payload, UTC+8 daily limit, 30-day rotation and withdrawal");
    }
}

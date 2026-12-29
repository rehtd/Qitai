package cn.qitai.hub;

import java.io.IOException;

/** No Android framework required. Exercise routing scopes and cookie isolation. */
public final class ProjectStateTest {
    private static final String LAN = "http://192.168.1.2:8787";
    private static final String TAIL = "http://100.65.1.3:8787";
    private static final String ID = "1234567890abcdef";
    private static final String enter = "/__qitai_enter?ticket=abcdefghijklmnopqrstuvwxyzABCDEF&project=" + ID;

    private static void reject(String link) throws Exception {
        try {
            ProjectState.parse(LAN,link,"fixture");
            throw new AssertionError("invalid project ticket accepted");
        } catch(IOException expected) { }
    }

    public static void main(String[] args) throws Exception {
        String host = "http://192.168.1.2:8800";
        String remote = "http://100.65.1.3:8800";
        String ticket = enter + "&kind=static";
        ProjectState local = ProjectState.parse(LAN,host+ticket,"fixture");
        ProjectState tail = ProjectState.parse(TAIL,remote+ticket,"fixture");
        assert local.matches(tail);
        assert tail.previous(host).equals(host);
        assert tail.previous(remote).isEmpty();
        assert tail.previous(host+"/other").isEmpty();
        assert tail.previous(host.replace("8800","8801")).isEmpty();
        assert !tail.matches(ProjectState.parse(LAN,host+ticket,"different signer"));
        assert !tail.matches(ProjectState.parse(LAN,host+ticket.replace(ID,"0123456789abcdef"),"fixture"));
        assert !tail.matches(ProjectState.parse(LAN,host.replace("8800","8801")+ticket,"fixture"));
        reject(remote+ticket);
        reject(host+ticket+"&kind=service");
        reject(host+ticket.replace("static","link"));
        reject(host.replace("8800","8787")+ticket);
        reject(host.replace("8800","65536")+ticket);
        reject(host.replace("http://","http://user@")+ticket);
        reject(host+ticket.replace("ticket=","ticket=%"));
        reject(host+"/");
        String name="app_"+ID+"_session", cookie = name+"=a=b; qitai_"+ID+"=grant; app_0123456789abcdef_other=secret";
        ProjectState service = ProjectState.parse(LAN,host+enter+"&kind=service","fixture");
        assert !local.matches(service);
        assert local.cookies(cookie).isEmpty();
        assert service.cookies(cookie).size()==1;
        assert service.cookies(cookie).get(name).equals("a=b");
        assert service.cookies(name+"=\nfoo\r\nBad: leak").isEmpty();
        String saved = "[[\"name\",\"它\\n它\"]]";
        String stamp = ProjectState.hash(saved);
        assert ProjectState.replaceable("new", "[]", "[]", "");
        assert ProjectState.replaceable("new", saved, "[]", stamp);
        assert ProjectState.replaceable(saved, saved, "[]", "");
        assert !ProjectState.replaceable("new", saved, "[]", "");
        assert !ProjectState.replaceable("[]", saved + "changed", "[]", stamp);
        assert !ProjectState.replaceable("{}", "{session=user2}", "{}", stamp);
        System.out.println("PASS authenticated project origin, signer, record conflicts, session and cookie isolation");
    }
}

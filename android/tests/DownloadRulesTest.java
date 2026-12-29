package cn.qitai.hub;

public final class DownloadRulesTest {
    public static void main(String[] args) {
        String base = "http://192.168.7.5:18701";
        assert DownloadRules.sameOrigin(base, base+"/result.png?id=1");
        assert DownloadRules.sameOrigin("https://r123.shared.invalid", "https://r123.shared.invalid/blob");
        for (String url : new String[]{null,"", "file:///tmp/out.txt","content://app/document/1",
                "https://192.168.7.5:18701","http://192.168.7.5:8787/file",
                "http://user@192.168.7.5:18701/", base+"@example.invalid/", "data:text/html,test",
                "http://192.168.7.5:18701.example.invalid/a", "http://[", "javascript:alert(1)"}) {
            assert !DownloadRules.sameOrigin(base,url);
        }
        assert DownloadRules.file("导出.png","image/png").mime.equals("image/png");
        assert DownloadRules.file("","image/png").name.equals("栖台下载.png");
        assert DownloadRules.file("data.csv","text/plain; charset=utf-8").mime.equals("text/csv");
        assert DownloadRules.file("diagram.zip","application/octet-stream").mime.equals("application/zip");
        assert DownloadRules.file("文档","application/pdf").name.equals("文档.pdf");
        assert DownloadRules.file("a.b.c.json","application/json").name.equals("a_b_c.json");
        assert DownloadRules.file("a.png","text/html")==null;
        assert DownloadRules.file("a.png","application/pdf")==null;
        assert DownloadRules.file("a","application/octet-stream")==null;
        for (String name : new String[]{"app.apk","../demo.png","../a.exe","private\\out.png","x.html",
                "a.js","a.svg","a.jar","out.png.exe","z\u202e.pdf","a\nb.png","secret:photo.png",
                "a\u0000.png","unsafe．apk","／hidden.png"}) {
            assert DownloadRules.file(name,"image/png")==null : name;
        }
        assert DownloadRules.CHUNK % 3 == 0 && DownloadRules.CHUNK < DownloadRules.MAX;
        System.out.println("PASS same-origin download policy, names, types and size bounds");
    }
}

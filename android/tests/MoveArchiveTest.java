package cn.qitai.hub;

import java.io.*;
import java.nio.file.*;
import java.util.Arrays;

/** Pure JVM migration checks with disposable data, no Android or real application files. */
public final class MoveArchiveTest {
    interface Action {void run() throws Exception;}
    static void reject(Action action) throws Exception {
        try{action.run();}catch(IOException expected){return;}
        throw new AssertionError("Unexpected successful import");
    }
    static MoveArchive archive(Path root) throws Exception {
        for(String name:new String[]{"files","private","profile"})Files.createDirectories(root.resolve(name));
        return new MoveArchive(root.resolve("files").toFile(),root.resolve("private").toFile(),root.resolve("profile").toFile());
    }
    static void write(Path file,byte[] data)throws Exception{
        Files.createDirectories(file.getParent());Files.write(file,data);
    }
    public static void main(String[] args) throws Exception {
        Path base=Paths.get(args[0]),src=base.resolve("old"),dst=base.resolve("fresh");
        MoveArchive source=archive(src),reader=archive(dst);
        String data="files/qitai-offline/one/file.bin",favorite="profile/Local Storage/leveldb/000003.ldb";
        write(src.resolve(data),new byte[300001]);
        write(src.resolve("private/received-v1/shelf.json"),"{}".getBytes("UTF-8"));
        write(src.resolve(favorite),new byte[]{9,8,7});
        write(src.resolve("files/qitai-web/slots"),new byte[]{1});
        write(src.resolve("profile/Cookies"),new byte[]{1});
        write(src.resolve("private/received-v1/resume-partial/unverified"),new byte[]{2});
        ByteArrayOutputStream buf=new ByteArrayOutputStream();
        byte[] settings="test".getBytes("UTF-8");
        source.write(buf,settings);
        byte[] bytes=buf.toByteArray();
        MoveArchive.Progress progress=(done,total)->{assert done<=total && total==300006;};
        for(int n:new int[]{2,1024,bytes.length-2}){
            reject(()->reader.receive(new ByteArrayInputStream(Arrays.copyOf(bytes,n)),progress));
            reader.finish(false);
            reader.empty();
        }
        byte[] damaged=bytes.clone();damaged[4000]^=1;
        reject(()->reader.receive(new ByteArrayInputStream(damaged),progress));
        reader.finish(false);
        for(String name:new String[]{"../other/file","qitai-web/slots","received-v1/../../escape","qitai-offline/./bad","IndexedDB/C:\\\\bad"}){
            ByteArrayOutputStream attack=new ByteArrayOutputStream();
            DataOutputStream out=new DataOutputStream(attack);
            out.writeUTF(MoveArchive.MAGIC);out.writeInt(1);out.write(0);out.writeInt(1);out.writeLong(0);out.writeUTF(name);
            reject(()->reader.receive(new ByteArrayInputStream(attack.toByteArray()),progress));
            reader.finish(false);
        }
        reader.receive(new ByteArrayInputStream(bytes),progress);
        reader.install();
        MoveArchive interrupted=archive(dst);
        interrupted.finish(false);
        interrupted.empty();
        assert !Files.exists(dst.resolve(data)) && Files.isRegularFile(src.resolve(data));
        assert Arrays.equals(reader.receive(new ByteArrayInputStream(bytes),progress),settings);
        reader.install();reader.finish(true);
        assert Files.size(dst.resolve(data))==300001 && Arrays.equals(Files.readAllBytes(dst.resolve(favorite)),new byte[]{9,8,7});
        assert !Files.exists(dst.resolve("files/qitai-web/slots")) && !Files.exists(dst.resolve("profile/Cookies"));
        assert !Files.exists(dst.resolve("private/received-v1/resume-partial/unverified"));
        reject(()->reader.receive(new ByteArrayInputStream(bytes),progress));
        assert Files.size(dst.resolve(data))==300001;
        System.out.println("PASS migration integrity, truncation, storage scope, crash rollback, occupied destination and source retention");
    }
}

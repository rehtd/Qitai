package cn.qitai.hub;

import java.io.*;
import java.nio.file.*;
import java.security.MessageDigest;
import java.util.*;

/**
 * Local transfer only. No general-purpose archive extractor, persistent export file,
 * cookies, executable UI bundles or signing keys. Both ends work in bounded memory.
 */
final class MoveArchive {
    static final int MAX_FILES=100000, MAX_HEADER=256*1024;
    static final long MAX_BYTES=128L*1024*1024*1024, RESERVE=16L*1024*1024;
    static final String MAGIC="qitai-local-move-1";
    interface Progress {void update(long bytes,long total);}
    final File files,privateDir,profile,stage;

    MoveArchive(File files,File privateDir,File profile) throws IOException {
        this.files=files.getCanonicalFile();
        this.privateDir=privateDir.getCanonicalFile();
        this.profile=profile.getCanonicalFile();
        stage=new File(this.privateDir,"move-v23-staging");
    }

    private static void ensure(boolean valid) throws IOException {
        if(!valid)throw new IOException("迁移内容不完整或格式不兼容。");
    }
    private static boolean allowed(String name){
        return name.equals("qitai-offline") || name.equals("received-v1") ||
                name.matches("inbox-[0-9a-f]{64}") ||
                name.equals("Local Storage") || name.equals("IndexedDB");
    }
    private File target(String name) throws IOException {
        ensure(allowed(name));
        File root=name.equals("received-v1")?privateDir:
                name.equals("Local Storage")||name.equals("IndexedDB")?profile:files;
        return new File(root,name);
    }
    private static File[] children(File dir) throws IOException {
        File[] list=dir.listFiles();
        ensure(list!=null);
        return list;
    }
    private List<File> roots() throws IOException {
        List<File> found=new ArrayList<>();
        for(String name:Arrays.asList("qitai-offline","received-v1","Local Storage","IndexedDB"))
            found.add(target(name));
        for(File sub:children(files))if(sub.getName().matches("inbox-[0-9a-f]{64}"))
            found.add(target(sub.getName()));
        return found;
    }
    void empty() throws IOException {
        for(File dir:roots())if(Files.isSymbolicLink(dir.toPath()) ||
                dir.exists() && (!dir.isDirectory() || children(dir).length!=0))
            throw new IOException("新栖台已有项目或网页进度，不能覆盖。两边数据均已保留。");
    }
    private static final class Part {
        final File file;
        final String path;
        final long size,modified;
        Part(File f,String p){file=f;path=p;size=f.length();modified=f.lastModified();}
    }
    private static void collect(File f,String path,List<Part> parts,int depth) throws IOException {
        ensure(depth<=24 && path.length()<=2048 && !Files.isSymbolicLink(f.toPath()));
        if(!f.exists())return;
        if(f.isDirectory()){
            for(File sub:children(f)){
                String name=sub.getName();
                if(depth==0 && path.equals("received-v1") && (name.startsWith("incoming-") || name.startsWith("resume-")))continue;
                if((path.startsWith("Local Storage/")||path.startsWith("IndexedDB/")) &&
                        (name.equals("LOCK")||name.equals("LOG")||name.equals("LOG.old")))continue;
                collect(sub,path+"/"+name,parts,depth+1);
            }
        } else {
            ensure(f.isFile() && parts.size()<MAX_FILES);
            parts.add(new Part(f,path));
        }
    }
    void write(OutputStream stream,byte[] header) throws Exception {
        ensure(header.length>0 && header.length<=MAX_HEADER);
        List<Part> parts=new ArrayList<>();
        for(File dir:roots())collect(dir,dir.getName(),parts,0);
        long total=0;
        for(Part part:parts){ensure(part.size<=MAX_BYTES-total);total+=part.size;}
        DataOutputStream out=new DataOutputStream(new BufferedOutputStream(stream,131072));
        out.writeUTF(MAGIC);
        out.writeInt(header.length);out.write(header);
        out.writeInt(parts.size());out.writeLong(total);
        byte[] buffer=new byte[131072];
        MessageDigest hash=MessageDigest.getInstance("SHA-256");
        for(Part part:parts){
            out.writeUTF(part.path);out.writeLong(part.size);
            long sent=0;
            try(InputStream file=new FileInputStream(part.file)){
                int n;
                while((n=file.read(buffer))!=-1){
                    out.write(buffer,0,n);hash.update(buffer,0,n);sent+=n;
                }
            }
            ensure(sent==part.size && part.file.lastModified()==part.modified);
            out.write(hash.digest());
        }
        out.writeUTF(MAGIC);out.flush();
    }

    private File destination(String path) throws IOException {
        ensure(path.length()<=2048 && !path.contains("\\") && path.indexOf(0)<0);
        String[] parts=path.split("/",-1);
        ensure(parts.length>1 && parts.length<=25 && allowed(parts[0]));
        for(String part:parts)ensure(!part.isEmpty() && !part.equals("..") && !part.equals("."));
        File file=new File(stage,path);
        ensure(file.equals(file.getCanonicalFile()));
        return file;
    }

    byte[] receive(InputStream stream,Progress progress) throws Exception {
        empty();
        ensure(stage.mkdir());
        DataInputStream in=new DataInputStream(new BufferedInputStream(stream,131072));
        ensure(MAGIC.equals(in.readUTF()));
        int size=in.readInt();
        ensure(size>0 && size<=MAX_HEADER);
        byte[] header=new byte[size];in.readFully(header);
        int count=in.readInt();long total=in.readLong();
        ensure(count>=0 && count<=MAX_FILES && total>=0 && total<=MAX_BYTES);
        if(stage.getUsableSpace()<total+RESERVE)throw new IOException("手机可用空间不足，请留出一份项目副本的空间。");
        byte[] buffer=new byte[131072], expected=new byte[32];
        MessageDigest hash=MessageDigest.getInstance("SHA-256");
        long done=0,notify=0;
        for(int i=0;i<count;i++){
            File dest=destination(in.readUTF());
            long left=in.readLong();
            ensure(left>=0 && left<=total-done);
            Files.createDirectories(dest.getParentFile().toPath());
            try(OutputStream file=Files.newOutputStream(dest.toPath(),StandardOpenOption.CREATE_NEW)){
                while(left>0){
                    int n=in.read(buffer,0,(int)Math.min(buffer.length,left));
                    ensure(n>0);
                    file.write(buffer,0,n);hash.update(buffer,0,n);
                    left-=n;done+=n;
                    if(done>=notify){progress.update(done,total);notify=done+4*1024*1024;}
                }
            }
            in.readFully(expected);
            ensure(MessageDigest.isEqual(expected,hash.digest()));
        }
        ensure(done==total && MAGIC.equals(in.readUTF()) && in.read()==-1);
        progress.update(done,total);
        return header;
    }

    // Commit only into verified empty destinations. The write-ahead plan makes each
    // rename reversible on a process kill before the preferences commit.
    void install() throws IOException {
        empty();
        List<String> names=new ArrayList<>();
        for(File sub:children(stage)){
            ensure(allowed(sub.getName()) && sub.isDirectory());
            names.add(sub.getName());
        }
        File plan=new File(stage,"plan");
        try(FileOutputStream raw=new FileOutputStream(plan);DataOutputStream out=new DataOutputStream(raw)){
            for(String name:names)out.writeUTF(name);
            out.writeUTF("");out.flush();raw.getFD().sync();
        }
        Files.move(plan.toPath(),new File(stage,"commit").toPath(),StandardCopyOption.ATOMIC_MOVE);
        for(String name:names){
            File dest=target(name);
            Files.createDirectories(dest.getParentFile().toPath());
            if(dest.exists())ensure(dest.isDirectory() && children(dest).length==0 && dest.delete());
            Files.move(new File(stage,name).toPath(),dest.toPath(),StandardCopyOption.ATOMIC_MOVE);
        }
    }
    boolean unfinished(){return stage.exists();}
    void finish(boolean committed) throws IOException {
        if(!unfinished())return;
        ensure(stage.isDirectory() && stage.equals(stage.getCanonicalFile()));
        File plan=new File(stage,"commit");
        if(!committed && plan.isFile()){
            try(DataInputStream in=new DataInputStream(new FileInputStream(plan))){
                for(String name;!(name=in.readUTF()).isEmpty();){
                    File dest=target(name),staged=new File(stage,name);
                    if(!staged.exists() && dest.isDirectory())
                        Files.move(dest.toPath(),staged.toPath(),StandardCopyOption.ATOMIC_MOVE);
                }
            }
            Files.delete(plan.toPath());
        }
        removeStage(stage);
    }
    private static void removeStage(File dir) throws IOException {
        if(!Files.isSymbolicLink(dir.toPath()) && dir.isDirectory())
            for(File child:children(dir))removeStage(child);
        Files.delete(dir.toPath());
    }
}

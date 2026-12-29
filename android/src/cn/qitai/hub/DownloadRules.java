package cn.qitai.hub;

import java.net.URI;
import java.text.Normalizer;
import java.util.Locale;

/** Allowed exports. A suggested name never becomes a filesystem path or an executable suffix. */
final class DownloadRules {
    static final int MAX = 32 * 1024 * 1024;
    static final int CHUNK = 48 * 1024;
    final String name, mime;

    private DownloadRules(String name, String mime) {
        this.name = name;
        this.mime = mime;
    }

    static boolean sameOrigin(String origin, String link) {
        if (origin == null || link == null || link.length() > 8192) return false;
        try {
            URI target = URI.create(link);
            return ("http".equals(target.getScheme()) || "https".equals(target.getScheme()))
                    && target.getHost() != null && target.getRawUserInfo() == null
                    && origin.equals(target.getScheme()+"://"+target.getRawAuthority());
        } catch (IllegalArgumentException e) { return false; }
    }

    static DownloadRules file(String display, String type) {
        String input = Normalizer.normalize(display, Normalizer.Form.NFKC).trim();
        if (input.length() > 255 || input.matches("(?s).*[\\p{Cc}\\p{Cf}\\\\/:*?\"<>|].*")) return null;
        int dot = input.lastIndexOf('.');
        String extension = dot < 0 ? "" : input.substring(dot + 1).toLowerCase(Locale.ROOT);
        String mime = type.split(";", -1)[0].trim().toLowerCase(Locale.ROOT);
        if (extension.isEmpty() || extension.equals("bin")) {
            switch (mime) {
                case "image/png": extension="png"; break;
                case "image/jpeg": extension="jpg"; break;
                case "image/webp": extension="webp"; break;
                case "image/gif": extension="gif"; break;
                case "application/pdf": extension="pdf"; break;
                case "application/json": extension="json"; break;
                case "text/plain": extension="txt"; break;
                case "text/csv": extension="csv"; break;
                case "application/zip": extension="zip"; break;
                case "audio/mpeg": extension="mp3"; break;
                case "audio/wav": extension="wav"; break;
                case "video/mp4": extension="mp4"; break;
                default: return null;
            }
        }
        String required;
        switch (extension) {
            case "png": required="image/png"; break;
            case "jpg": case "jpeg": required="image/jpeg"; break;
            case "webp": required="image/webp"; break;
            case "gif": required="image/gif"; break;
            case "pdf": required="application/pdf"; break;
            case "json": required="application/json"; break;
            case "txt": required="text/plain"; break;
            case "csv": required="text/csv"; break;
            case "zip": required="application/zip"; break;
            case "mp3": required="audio/mpeg"; break;
            case "wav": required="audio/wav"; break;
            case "mp4": required="video/mp4"; break;
            default: return null;
        }
        if (!mime.isEmpty() && !mime.equals(required) && !mime.equals("application/octet-stream")
                && !(mime.equals("text/plain") && (extension.equals("json") || extension.equals("csv")))
                && !(mime.equals("application/x-zip-compressed") && extension.equals("zip"))
                && !(mime.equals("audio/x-wav") && extension.equals("wav"))) return null;

        String stem = (dot < 0 ? input : input.substring(0, dot)).replace('.', '_').trim();
        if (stem.isEmpty()) stem = "栖台下载";
        if (stem.length() > 64) stem = stem.substring(0, Character.isHighSurrogate(stem.charAt(63)) ? 63 : 64);
        return new DownloadRules(stem + "." + extension, required);
    }
}

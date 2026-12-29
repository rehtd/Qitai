package cn.qitai.hub;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.KeyFactory;
import java.security.MessageDigest;
import java.security.PublicKey;
import java.security.Signature;
import java.security.spec.X509EncodedKeySpec;
import java.util.Arrays;
import java.util.Base64;
import java.util.Locale;
import org.json.JSONObject;

/** The universal client pins one server for offline data. Executing manager UI needs separate consent. */
final class PairingIdentity {
    // Standard uncompressed P-256 SubjectPublicKeyInfo, including the point format byte.
    private static final byte[] SPKI_PREFIX = Base64.getDecoder().decode("MFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE");
    final String encoded, fingerprint;
    private final PublicKey key;

    PairingIdentity(String encoded) throws Exception {
        byte[] der = Base64.getDecoder().decode(encoded);
        require(der.length == SPKI_PREFIX.length + 64
                && Arrays.equals(Arrays.copyOf(der, SPKI_PREFIX.length), SPKI_PREFIX)
                && encoded.equals(Base64.getEncoder().encodeToString(der)));
        key = KeyFactory.getInstance("EC").generatePublic(new X509EncodedKeySpec(der));
        this.encoded = encoded;
        byte[] digest = MessageDigest.getInstance("SHA-256").digest(der);
        StringBuilder label = new StringBuilder();
        for (int i = 0; i < 8; i++) {
            if (i > 0 && i % 2 == 0) label.append(' ');
            label.append(String.format(Locale.ROOT, "%02X", digest[i] & 255));
        }
        fingerprint = label.toString();
    }

    private static void require(boolean valid) throws IOException {
        if (!valid) throw new IOException("无法验证电脑身份，请检查连接地址和电脑版本。");
    }

    private JSONObject payload(JSONObject wrapper) throws Exception {
        byte[] bytes = Base64.getDecoder().decode(wrapper.getString("payload"));
        Signature verifier = Signature.getInstance("SHA256withECDSA");
        verifier.initVerify(key);
        verifier.update(bytes);
        require(verifier.verify(Base64.getDecoder().decode(wrapper.getString("signature"))));
        return new JSONObject(new String(bytes, StandardCharsets.UTF_8));
    }

    /** Check a fresh proof before sending any pairing code. A pin survives disconnects. */
    static PairingIdentity verify(String proof, String nonce, String pinnedKey) throws Exception {
        return verify(proof, nonce, pinnedKey, null);
    }

    static PairingIdentity probe(String proof, String nonce, String pinnedKey, String origin) throws Exception {
        require(!pinnedKey.isEmpty() && origin != null && !origin.isEmpty());
        return verify(proof, nonce, pinnedKey, origin);
    }

    private static PairingIdentity verify(String proof, String nonce, String pinnedKey, String origin) throws Exception {
        require(nonce.matches("[0-9a-f]{32}") && proof.length() <= 4096);
        JSONObject wrapper = new JSONObject(proof);
        PairingIdentity identity = new PairingIdentity(wrapper.getString("publicKey"));
        JSONObject body = identity.payload(wrapper);
        if (origin == null) require("qitai-pair-v1".equals(body.get("app")));
        else require("qitai-probe-v1".equals(body.get("app")) && origin.equals(body.get("origin")));
        require(nonce.equals(body.get("nonce"))
                && identity.encoded.equals(body.get("publicKey")));
        if (!pinnedKey.isEmpty() && !pinnedKey.equals(identity.encoded))
            throw new IOException("这台电脑的身份与原配对不符。请连接原电脑，或恢复原电脑的签名备份。");
        return identity;
    }

    /** Authenticate a paired response without ever staging or executing server-supplied UI. */
    void verifyRelease(String envelope) throws Exception {
        require(envelope.length() <= 65536);
        JSONObject body = payload(new JSONObject(envelope));
        require("qitai".equals(body.get("app")) && body.getInt("version") > 0
                && body.getString("sha256").matches("[0-9a-f]{64}"));
    }
}

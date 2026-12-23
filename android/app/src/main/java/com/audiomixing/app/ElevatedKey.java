package com.audiomixing.app;

import android.content.Context;
import android.content.SharedPreferences;
import android.util.Base64;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.security.KeyFactory;
import java.security.KeyPair;
import java.security.KeyPairGenerator;
import java.security.PrivateKey;
import java.security.SecureRandom;
import java.security.Signature;
import java.security.cert.Certificate;
import java.security.cert.CertificateFactory;
import java.security.interfaces.RSAPrivateKey;
import java.security.interfaces.RSAPublicKey;
import java.security.spec.PKCS8EncodedKeySpec;
import java.text.SimpleDateFormat;
import java.util.Calendar;
import java.util.Date;
import java.util.Locale;
import java.util.TimeZone;

/**
 * ★ 2.65：本机无线调试配对用的 RSA 密钥 + 自签证书（照 NectarLink AdbKey 的最简 X.509 生成）。
 * 存在 App 私有 noBackupFilesDir 里；adbd 只认配对时这把公钥。
 */
final class ElevatedKey {
    private static final String DIR = "elevated_adb";
    private static final String BACKUP_DIR = "elevated_adb_backup";
    private static final String KEY_FILE = "adb.key";
    private static final String CERT_FILE = "adb.crt";
    private static final String PREF_NAME = "audiomixing";
    private static final String PREF_PRIV = "elevated_key_priv";
    private static final String PREF_CERT = "elevated_key_cert";
    private static final long DAY = 24L * 3600 * 1000;
    private static ElevatedKey cached;

    final PrivateKey privateKey;
    final Certificate certificate;

    private ElevatedKey(PrivateKey privateKey, Certificate certificate) {
        this.privateKey = privateKey;
        this.certificate = certificate;
    }

    /**
     * ★ 2.54.20：用户反馈「设备更新软件后无线调试要反复重新配对」。
     * 无线调试只认配对时那把 RSA 公钥；原来密钥只放 noBackupFilesDir 一份，
     * 有的 ROM/更新路径会清掉/丢失它 → 下次启动重新生成新密钥 → adbd 不认 →
     * 又要重新配对。这里同时保存三份（noBackupFilesDir、filesDir 备份目录、
     * SharedPreferences Base64），更新后任意一份还在就能还原同一把密钥；
     * 老版本只有 noBackup 一份的设备第一次启动会自动补齐另外两份。
     */
    static synchronized ElevatedKey load(Context ctx) {
        if (cached != null) {
            return cached;
        }
        File dir = new File(ctx.getNoBackupFilesDir(), DIR);
        File backupDir = new File(ctx.getFilesDir(), BACKUP_DIR);
        ElevatedKey found = tryLoad(readIfExists(new File(dir, KEY_FILE)),
                readIfExists(new File(dir, CERT_FILE)));
        if (found == null) {
            found = tryLoad(readIfExists(new File(backupDir, KEY_FILE)),
                    readIfExists(new File(backupDir, CERT_FILE)));
        }
        if (found == null) {
            try {
                SharedPreferences sp = ctx.getSharedPreferences(PREF_NAME, Context.MODE_PRIVATE);
                String p = sp.getString(PREF_PRIV, "");
                String c = sp.getString(PREF_CERT, "");
                if (p != null && c != null && p.length() > 0 && c.length() > 0) {
                    found = tryLoad(Base64.decode(p, Base64.DEFAULT),
                            Base64.decode(c, Base64.DEFAULT));
                }
            } catch (Throwable ignored) {
            }
        }
        if (found != null) {
            cached = found;
            mirror(ctx, dir, backupDir, found);
            return cached;
        }
        try {
            KeyPairGenerator gen = KeyPairGenerator.getInstance("RSA");
            gen.initialize(2048, new SecureRandom());
            KeyPair pair = gen.generateKeyPair();
            byte[] der = selfSignedCertificate(pair, "CN=AudioMixing");
            Certificate cert = CertificateFactory.getInstance("X.509")
                    .generateCertificate(new java.io.ByteArrayInputStream(der));
            found = new ElevatedKey(pair.getPrivate(), cert);
            mirror(ctx, dir, backupDir, found);
            cached = found;
            return cached;
        } catch (Throwable t) {
            throw new IllegalStateException("生成无线调试密钥失败：" + t);
        }
    }

    private static ElevatedKey tryLoad(byte[] privDer, byte[] certDer) {
        if (privDer == null || certDer == null || privDer.length == 0 || certDer.length == 0) {
            return null;
        }
        try {
            PrivateKey key = KeyFactory.getInstance("RSA").generatePrivate(
                    new PKCS8EncodedKeySpec(privDer));
            Certificate cert = CertificateFactory.getInstance("X.509")
                    .generateCertificate(new java.io.ByteArrayInputStream(certDer));
            if (matches(key, cert)) {
                return new ElevatedKey(key, cert);
            }
        } catch (Throwable ignored) {
        }
        return null;
    }

    private static byte[] readIfExists(File f) {
        if (f == null || !f.isFile()) {
            return null;
        }
        try {
            return readAll(f);
        } catch (Throwable t) {
            return null;
        }
    }

    private static void mirror(Context ctx, File dir, File backupDir, ElevatedKey key) {
        try {
            byte[] privDer = key.privateKey.getEncoded();
            byte[] certDer = key.certificate.getEncoded();
            writePair(dir, privDer, certDer);
            writePair(backupDir, privDer, certDer);
            SharedPreferences sp = ctx.getSharedPreferences(PREF_NAME, Context.MODE_PRIVATE);
            sp.edit()
                    .putString(PREF_PRIV, Base64.encodeToString(privDer, Base64.NO_WRAP))
                    .putString(PREF_CERT, Base64.encodeToString(certDer, Base64.NO_WRAP))
                    .apply();
        } catch (Throwable ignored) {
        }
    }

    private static void writePair(File dir, byte[] privDer, byte[] certDer) {
        try {
            dir.mkdirs();
            writeAll(new File(dir, CERT_FILE), certDer);
            writeAll(new File(dir, KEY_FILE), privDer);
        } catch (Throwable ignored) {
        }
    }

    /** 当前是否还留着配对用的密钥（判断 prefs 标记丢失时能否自动恢复配对状态）。 */
    static synchronized boolean hasStored(Context ctx) {
        if (ctx == null) {
            return false;
        }
        try {
            File dir = new File(ctx.getNoBackupFilesDir(), DIR);
            File backupDir = new File(ctx.getFilesDir(), BACKUP_DIR);
            if (new File(dir, KEY_FILE).isFile() || new File(backupDir, KEY_FILE).isFile()) {
                return true;
            }
            SharedPreferences sp = ctx.getSharedPreferences(PREF_NAME, Context.MODE_PRIVATE);
            String p = sp.getString(PREF_PRIV, "");
            return p != null && p.length() > 0;
        } catch (Throwable t) {
            return false;
        }
    }

    static synchronized void delete(Context ctx) {
        cached = null;
        try {
            File dir = new File(ctx.getNoBackupFilesDir(), DIR);
            new File(dir, KEY_FILE).delete();
            new File(dir, CERT_FILE).delete();
            File backupDir = new File(ctx.getFilesDir(), BACKUP_DIR);
            new File(backupDir, KEY_FILE).delete();
            new File(backupDir, CERT_FILE).delete();
            ctx.getSharedPreferences(PREF_NAME, Context.MODE_PRIVATE).edit()
                    .remove(PREF_PRIV).remove(PREF_CERT).apply();
        } catch (Throwable ignored) {
        }
    }

    private static boolean matches(PrivateKey key, Certificate cert) {
        if (!(key instanceof RSAPrivateKey) || !(cert.getPublicKey() instanceof RSAPublicKey)) {
            return false;
        }
        return ((RSAPrivateKey) key).getModulus().equals(((RSAPublicKey) cert.getPublicKey()).getModulus());
    }

    private static byte[] readAll(File f) throws Exception {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        FileInputStream in = new FileInputStream(f);
        try {
            byte[] buf = new byte[4096];
            int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
        } finally {
            in.close();
        }
        return out.toByteArray();
    }

    private static void writeAll(File f, byte[] data) throws Exception {
        FileOutputStream out = new FileOutputStream(f);
        try {
            out.write(data);
        } finally {
            out.close();
        }
    }

    /** 极简 X.509 v3 自签证书（SHA256withRSA，30 年有效），DER 编码。 */
    private static byte[] selfSignedCertificate(KeyPair pair, String name) throws Exception {
        byte[] sha256WithRsa = sequence(
                oid(new byte[]{0x2a, (byte) 0x86, 0x48, (byte) 0x86, (byte) 0xf7, 0x0d, 0x01, 0x01, 0x0b}),
                new byte[]{0x05, 0x00});
        byte[] subject = name(name);
        long now = System.currentTimeMillis();
        byte[] tbs = sequence(
                tlv(0xa0, integer(BigInteger.valueOf(2))),
                integer(new BigInteger(64, new SecureRandom()).add(BigInteger.ONE)),
                sha256WithRsa,
                subject,
                sequence(time(new Date(now - DAY)), time(new Date(now + 30 * 365 * DAY))),
                subject,
                pair.getPublic().getEncoded());
        Signature sig = Signature.getInstance("SHA256withRSA");
        sig.initSign(pair.getPrivate());
        sig.update(tbs);
        byte[] signature = sig.sign();
        byte[] bit = new byte[signature.length + 1];
        System.arraycopy(signature, 0, bit, 1, signature.length);
        return sequence(tbs, sha256WithRsa, tlv(0x03, bit));
    }

    private static byte[] tlv(int tag, byte[] content) {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        out.write(tag);
        int n = content.length;
        if (n < 0x80) {
            out.write(n);
        } else if (n < 0x100) {
            out.write(0x81);
            out.write(n);
        } else if (n < 0x10000) {
            out.write(0x82);
            out.write(n >> 8);
            out.write(n & 0xff);
        } else {
            out.write(0x83);
            out.write(n >> 16);
            out.write((n >> 8) & 0xff);
            out.write(n & 0xff);
        }
        out.write(content, 0, content.length);
        return out.toByteArray();
    }

    private static byte[] sequence(byte[]... parts) {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        for (byte[] p : parts) out.write(p, 0, p.length);
        return tlv(0x30, out.toByteArray());
    }

    private static byte[] integer(BigInteger v) {
        return tlv(0x02, v.toByteArray());
    }

    private static byte[] oid(byte[] encoded) {
        return tlv(0x06, encoded);
    }

    private static byte[] name(String dn) {
        byte[] commonName = oid(new byte[]{0x55, 0x04, 0x03});
        byte[] value = tlv(0x0c, dn.replaceFirst("^CN=", "").getBytes(StandardCharsets.UTF_8));
        return sequence(tlv(0x31, sequence(commonName, value)));
    }

    private static byte[] time(Date date) {
        TimeZone utc = TimeZone.getTimeZone("UTC");
        Calendar cal = Calendar.getInstance(utc);
        cal.setTime(date);
        int year = cal.get(Calendar.YEAR);
        if (year < 2050) {
            SimpleDateFormat fmt = new SimpleDateFormat("yyMMddHHmmss'Z'", Locale.ROOT);
            fmt.setTimeZone(utc);
            return tlv(0x17, fmt.format(date).getBytes(StandardCharsets.US_ASCII));
        }
        SimpleDateFormat fmt = new SimpleDateFormat("yyyyMMddHHmmss'Z'", Locale.ROOT);
        fmt.setTimeZone(utc);
        return tlv(0x18, fmt.format(date).getBytes(StandardCharsets.US_ASCII));
    }
}

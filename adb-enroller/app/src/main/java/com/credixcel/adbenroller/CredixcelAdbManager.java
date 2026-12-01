package com.credixcel.adbenroller;

import android.content.Context;
import android.os.Build;
import android.sun.misc.BASE64Encoder;
import android.sun.security.provider.X509Factory;
import android.sun.security.x509.*;

import androidx.annotation.NonNull;

import java.io.*;
import java.nio.charset.StandardCharsets;
import java.security.*;
import java.security.cert.Certificate;
import java.security.cert.CertificateFactory;
import java.security.spec.PKCS8EncodedKeySpec;
import java.util.Date;
import java.util.Random;

import io.github.muntashirakon.adb.AbsAdbConnectionManager;

public final class CredixcelAdbManager extends AbsAdbConnectionManager {
    private static CredixcelAdbManager instance;
    private final PrivateKey privateKey;
    private final Certificate certificate;

    public static synchronized CredixcelAdbManager get(Context context) throws Exception {
        if (instance == null) instance = new CredixcelAdbManager(context.getApplicationContext());
        return instance;
    }

    private CredixcelAdbManager(Context context) throws Exception {
        setApi(Build.VERSION.SDK_INT);
        PrivateKey key = loadPrivateKey(context);
        Certificate cert = loadCertificate(context);
        if (key == null || cert == null) {
            KeyPairGenerator generator = KeyPairGenerator.getInstance("RSA");
            generator.initialize(2048, new SecureRandom());
            KeyPair pair = generator.generateKeyPair();
            key = pair.getPrivate();
            cert = createCertificate(pair);
            savePrivateKey(context, key);
            saveCertificate(context, cert);
        }
        privateKey = key;
        certificate = cert;
    }

    private static Certificate createCertificate(KeyPair pair) throws Exception {
        String algorithm = "SHA512withRSA";
        Date from = new Date();
        Date to = new Date(System.currentTimeMillis() + 365L * 24 * 60 * 60 * 1000);
        X500Name name = new X500Name("CN=CREDIXCEL ADB Enroller");
        CertificateExtensions extensions = new CertificateExtensions();
        extensions.set("SubjectKeyIdentifier",
                new SubjectKeyIdentifierExtension(new KeyIdentifier(pair.getPublic()).getIdentifier()));
        X509CertInfo info = new X509CertInfo();
        info.set("version", new CertificateVersion(2));
        info.set("serialNumber", new CertificateSerialNumber(new SecureRandom().nextInt() & Integer.MAX_VALUE));
        info.set("algorithmID", new CertificateAlgorithmId(AlgorithmId.get(algorithm)));
        info.set("subject", new CertificateSubjectName(name));
        info.set("key", new CertificateX509Key(pair.getPublic()));
        info.set("validity", new CertificateValidity(from, to));
        info.set("issuer", new CertificateIssuerName(name));
        info.set("extensions", extensions);
        X509CertImpl result = new X509CertImpl(info);
        result.sign(pair.getPrivate(), algorithm);
        return result;
    }

    private static PrivateKey loadPrivateKey(Context context) throws Exception {
        File file = new File(context.getFilesDir(), "adb-private.pk8");
        if (!file.exists()) return null;
        byte[] bytes = readAll(new FileInputStream(file));
        return KeyFactory.getInstance("RSA").generatePrivate(new PKCS8EncodedKeySpec(bytes));
    }

    private static Certificate loadCertificate(Context context) throws Exception {
        File file = new File(context.getFilesDir(), "adb-cert.der");
        if (!file.exists()) return null;
        return CertificateFactory.getInstance("X.509").generateCertificate(new FileInputStream(file));
    }

    private static void savePrivateKey(Context context, PrivateKey key) throws Exception {
        try (FileOutputStream out = new FileOutputStream(new File(context.getFilesDir(), "adb-private.pk8"))) {
            out.write(key.getEncoded());
        }
    }

    private static void saveCertificate(Context context, Certificate cert) throws Exception {
        try (FileOutputStream out = new FileOutputStream(new File(context.getFilesDir(), "adb-cert.der"))) {
            out.write(cert.getEncoded());
        }
    }

    private static byte[] readAll(InputStream input) throws IOException {
        try (InputStream in = input; ByteArrayOutputStream out = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[8192];
            int count;
            while ((count = in.read(buffer)) != -1) out.write(buffer, 0, count);
            return out.toByteArray();
        }
    }

    @NonNull @Override protected PrivateKey getPrivateKey() { return privateKey; }
    @NonNull @Override protected Certificate getCertificate() { return certificate; }
    @NonNull @Override protected String getDeviceName() { return "CREDIXCEL-ADB-Enroller"; }
}

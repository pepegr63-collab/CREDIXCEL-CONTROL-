package com.credixcel.adbenroller;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.Context;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import android.net.wifi.WifiManager;
import android.net.Uri;
import android.os.Bundle;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import androidx.annotation.Nullable;

import io.github.muntashirakon.adb.AdbStream;

import java.io.*;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.InetAddress;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import android.os.Handler;
import android.os.Looper;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Base64;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import org.json.JSONObject;

public class MainActivity extends Activity {
    private static final int PICK_APK = 4101;
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private EditText server, adminPassword, host, pairingPort, pairingCode, connectPort;
    private NsdManager nsd;
    private WifiManager.MulticastLock multicastLock;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final Map<String, Integer> discoveredPairPorts = new LinkedHashMap<>();
    private final Map<String, Integer> discoveredConnectPorts = new LinkedHashMap<>();
    private final Map<String, String> discoveredNames = new LinkedHashMap<>();
    private final List<NsdManager.DiscoveryListener> activeDiscoveries = new ArrayList<>();
    private TextView discoveryStatus;
    private boolean scanning = false;
    private TextView output;
    private Button installButton;
    private volatile boolean installInProgress = false;
    private CredixcelAdbManager adb;
    private Uri apkUri;
    private String apkHash = "";
    private String targetModel = "";
    private String androidVersion = "";
    private volatile String sessionIdValue = "";
    private volatile String sessionTokenValue = "";
    private volatile String adminToken = "";
    private volatile String serverValue = "";

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        buildUi();
        nsd = (NsdManager) getSystemService(Context.NSD_SERVICE);
        log("CREDIXCEL ADB Enroller 0.4.1\nEnrolamiento de equipos nuevos y registro automático.");
    }

    private void buildUi() {
        ScrollView scroll = new ScrollView(this);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(28, 24, 28, 24);
        scroll.addView(root);
        setContentView(scroll);

        TextView title = new TextView(this);
        title.setText("CREDIXCEL ADB Enroller");
        title.setTextSize(23);
        root.addView(title);

        server = field(root, "Servidor HTTPS (entorno de pruebas)", "https://credixcel-adb-test-server-rohl.onrender.com");
        server.setEnabled(false);
        Button scan = button(root, "Buscar equipos automáticamente en esta Wi-Fi");
        scan.setOnClickListener(v -> discoverDevices());
        discoveryStatus = new TextView(this);
        discoveryStatus.setText("La búsqueda detecta los puertos ADB; el modelo se lee al conectar.");
        root.addView(discoveryStatus);
        adminPassword = field(root, "Contraseña de administrador del panel", "");
        adminPassword.setInputType(android.text.InputType.TYPE_CLASS_TEXT | android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD);
        Button login = button(root, "Iniciar sesión y preparar enrolamiento nuevo");
        login.setOnClickListener(v -> adminLogin());
        host = field(root, "IP del equipo Android", "");
        pairingPort = field(root, "Puerto de emparejamiento (Wireless debugging)", "");
        pairingCode = field(root, "Código de 6 dígitos", "");
        connectPort = field(root, "Puerto de depuración (pantalla principal)", "");

        Button pair = button(root, "1. Emparejar y conectar por ADB");
        pair.setOnClickListener(v -> pairAndInspect());

        Button choose = button(root, "2. Seleccionar APK CREDIXCEL 1.4.1");
        choose.setOnClickListener(v -> {
            Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT);
            intent.setType("application/vnd.android.package-archive");
            intent.addCategory(Intent.CATEGORY_OPENABLE);
            startActivityForResult(intent, PICK_APK);
        });

        installButton = button(root, "3. Instalar APK en el equipo conectado");
        installButton.setOnClickListener(v -> installSelectedApk());

        Button owner = button(root, "4. Establecer Device Owner (confirmación)");
        owner.setOnClickListener(v -> confirmSetDeviceOwner());

        output = new TextView(this);
        output.setTextIsSelectable(true);
        output.setTextSize(14);
        output.setPadding(0, 20, 0, 20);
        root.addView(output, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
    }

    private EditText field(LinearLayout root, String label, String value) {
        TextView text = new TextView(this);
        text.setText(label);
        root.addView(text);
        EditText edit = new EditText(this);
        edit.setSingleLine(true);
        edit.setText(value);
        root.addView(edit);
        return edit;
    }

    private Button button(LinearLayout root, String label) {
        Button b = new Button(this);
        b.setText(label);
        root.addView(b);
        return b;
    }

    private void log(String message) {
        runOnUiThread(() -> output.setText(message));
    }

    private String value(EditText e) { return e.getText().toString().trim(); }


    private void discoverDevices() {
        if (scanning) return;
        if (nsd == null) {
            discoveryStatus.setText("mDNS no disponible. Introduce IP y puertos manualmente.");
            return;
        }
        discoveredPairPorts.clear();
        discoveredConnectPorts.clear();
        discoveredNames.clear();
        scanning = true;
        discoveryStatus.setText("Buscando equipos ADB en la Wi-Fi (12 segundos)...");
        try {
            WifiManager wifi = (WifiManager) getApplicationContext().getSystemService(Context.WIFI_SERVICE);
            if (wifi != null) {
                multicastLock = wifi.createMulticastLock("credixcel-adb-discovery");
                multicastLock.setReferenceCounted(false);
                multicastLock.acquire();
            }
            startDiscovery("_adb-tls-pairing._tcp.", true);
            startDiscovery("_adb-tls-connect._tcp.", false);
            mainHandler.postDelayed(this::finishDiscovery, 12000);
        } catch (Exception e) {
            finishDiscovery();
            discoveryStatus.setText("No se pudo iniciar la búsqueda: " + describeException(e));
        }
    }

    private void startDiscovery(String serviceType, boolean pairing) {
        NsdManager.DiscoveryListener listener = new NsdManager.DiscoveryListener() {
            @Override public void onDiscoveryStarted(String type) {}
            @Override public void onServiceFound(NsdServiceInfo service) {
                if (!serviceType.equals(service.getServiceType())) return;
                try {
                    nsd.resolveService(service, new NsdManager.ResolveListener() {
                        @Override public void onResolveFailed(NsdServiceInfo info, int errorCode) {}
                        @Override public void onServiceResolved(NsdServiceInfo info) {
                            InetAddress address = info.getHost();
                            if (address == null) return;
                            String ip = address.getHostAddress();
                            synchronized (discoveredPairPorts) {
                                if (pairing) discoveredPairPorts.put(ip, info.getPort());
                                else discoveredConnectPorts.put(ip, info.getPort());
                                discoveredNames.put(ip, info.getServiceName());
                            }
                        }
                    });
                } catch (Exception ignored) {}
            }
            @Override public void onServiceLost(NsdServiceInfo service) {}
            @Override public void onDiscoveryStopped(String type) {}
            @Override public void onStartDiscoveryFailed(String type, int code) {
                try { nsd.stopServiceDiscovery(this); } catch (Exception ignored) {}
            }
            @Override public void onStopDiscoveryFailed(String type, int code) {
                try { nsd.stopServiceDiscovery(this); } catch (Exception ignored) {}
            }
        };
        activeDiscoveries.add(listener);
        nsd.discoverServices(serviceType, NsdManager.PROTOCOL_DNS_SD, listener);
    }

    private void finishDiscovery() {
        for (NsdManager.DiscoveryListener listener : new ArrayList<>(activeDiscoveries)) {
            try { nsd.stopServiceDiscovery(listener); } catch (Exception ignored) {}
        }
        activeDiscoveries.clear();
        scanning = false;
        if (multicastLock != null && multicastLock.isHeld()) {
            try { multicastLock.release(); } catch (Exception ignored) {}
        }
        List<String> candidates = new ArrayList<>();
        synchronized (discoveredPairPorts) {
            for (String ip : discoveredPairPorts.keySet()) {
                if (discoveredConnectPorts.containsKey(ip)) candidates.add(ip);
            }
        }
        if (candidates.isEmpty()) {
            discoveryStatus.setText("No se encontró un equipo con ambos servicios ADB. Confirma misma Wi-Fi y Depuración inalámbrica activa; también puedes introducir IP y puertos manualmente.");
        } else if (candidates.size() == 1) {
            selectDiscoveredDevice(candidates.get(0));
            discoveryStatus.setText("Equipo detectado: IP y puertos completados. El modelo aparecerá al conectar.");
        } else {
            String[] labels = new String[candidates.size()];
            for (int i = 0; i < candidates.size(); i++) {
                String ip = candidates.get(i);
                labels[i] = discoveredNames.get(ip) + " — " + ip;
            }
            new AlertDialog.Builder(this).setTitle("Selecciona el equipo Android")
                .setItems(labels, (dialog, which) -> {
                    selectDiscoveredDevice(candidates.get(which));
                    discoveryStatus.setText("Equipo seleccionado. Conecta para identificar el modelo.");
                }).setNegativeButton("Cancelar", null).show();
        }
    }

    private void selectDiscoveredDevice(String ip) {
        host.setText(ip);
        pairingPort.setText(String.valueOf(discoveredPairPorts.get(ip)));
        connectPort.setText(String.valueOf(discoveredConnectPorts.get(ip)));
    }

    private void pairAndInspect() {
        serverValue = value(server);
        serverValue = value(server);
        final String ipValue = value(host);
        final String pairPortValue = value(pairingPort);
        final String adbPortValue = value(connectPort);
        final String pinValue = value(pairingCode);
        worker.execute(() -> {
            String stage = "validación inicial";
            try {
                String ip = ipValue;
                int pairPort = Integer.parseInt(pairPortValue);
                int adbPort = Integer.parseInt(adbPortValue);
                String pin = pinValue;
                runOnUiThread(() -> pairingCode.setText(""));
                if (adminToken.isEmpty()) throw new IllegalStateException("Primero inicia sesión como administrador.");
                if (ip.isEmpty() || pin.length() != 6) {
                    throw new IllegalArgumentException("Completa IP y PIN de 6 dígitos de Depuración inalámbrica.");
                }
                log("Emparejando con el equipo Android autorizado...");
                stage = "inicialización del cliente ADB";
                adb = CredixcelAdbManager.get(this);
                adb.setTimeout(30, java.util.concurrent.TimeUnit.SECONDS);
                stage = "emparejamiento Wireless debugging";
                adb.pair(ip, pairPort, pin);
                log("Emparejamiento aceptado. Conectando al puerto de depuración...");
                stage = "conexión ADB";
                if (!adb.connect(ip, adbPort)) throw new IOException("La biblioteca ADB no confirmó la conexión. Comprueba el puerto de depuración actual.");
                stage = "preparación segura del registro";
                createNewEnrollmentSession();
                report("CONNECTED", "", "");
                stage = "inspección del equipo";
                inspectTarget();
            } catch (Exception e) {
                String detail = "Falló la etapa: " + stage + "\n" + describeException(e);
                try { if (adb != null) adb.disconnect(); } catch (Exception closeError) {
                    detail += "\nError al cerrar ADB: " + describeException(closeError);
                }
                adb = null;
                fail(detail);
            }
        });
    }

    private void inspectTarget() throws Exception {
        log("Inspección ADB: consultando modelo del equipo...");
        String model = shell("getprop ro.product.model").trim();
        log("Inspección ADB: consultando versión de Android...");
        String version = shell("getprop ro.build.version.release").trim();
        log("Inspección ADB: comprobando nivel de API...");
        int sdk = Integer.parseInt(shell("getprop ro.build.version.sdk").trim());
        if (sdk < 30) throw new IllegalStateException("El equipo requiere Android 11 o superior para emparejamiento ADB inalámbrico.");
        log("Inspección ADB: consultando Device Owner...");
        String owners = shell("dpm list-owners").trim();
        log("Inspección ADB: comprobando instalación de CREDIXCEL...");
        String installed = shell("pm path com.credixcel.control").trim();
        targetModel = model;
        androidVersion = version;
        report("INSPECTED", model, version);
        log("Conectado al equipo.\nModelo: " + model + "\nAndroid: " + version +
                "\nDevice Owner actual:\n" + owners + "\n\nCREDIXCEL instalado:\n" +
                (installed.isEmpty() ? "No" : installed) +
                "\n\nSelecciona el APK correcto y continúa. No se ha cambiado el propietario.");
    }

    private void setInstallUi(boolean busy, String message) {
        runOnUiThread(() -> {
            installInProgress = busy;
            if (installButton != null) {
                installButton.setEnabled(!busy);
                installButton.setText(busy ? "Instalando APK... espera" : "3. Instalar APK en el equipo conectado");
            }
            if (message != null && !message.isEmpty()) log(message);
        });
    }

    private void installSelectedApk() {
        if (installInProgress) return;
        if (apkUri == null) {
            log("No se inició la instalación: primero selecciona el APK CREDIXCEL 1.4.1.");
            return;
        }
        setInstallUi(true, "Preparando instalación...\nComprobando y recuperando la conexión ADB.");
        worker.execute(() -> {
            try {
                // Android's document picker can pause/recreate the Activity or leave
                // the ADB transport marked disconnected. Reuse the saved wireless
                // debugging authorization and reconnect to the current connect port.
                if (adb == null) adb = CredixcelAdbManager.get(getApplicationContext());
                if (adb == null || !adb.isConnected()) {
                    String currentHost = value(host);
                    String currentPort = value(connectPort);
                    if (currentHost.isEmpty() || currentPort.isEmpty()) {
                        throw new IllegalStateException("Falta la IP o el puerto de depuración. Vuelve a conectar por el paso 1.");
                    }
                    setInstallUi(true, "La conexión ADB se interrumpió al seleccionar el APK. Reconectando al equipo...");
                    if (!adb.connect(currentHost, Integer.parseInt(currentPort)) || !adb.isConnected()) {
                        throw new IllegalStateException("No se pudo recuperar ADB en " + currentHost + ":" + currentPort
                                + ". Vuelve al paso 1 y conecta usando el puerto actual de Depuración inalámbrica.");
                    }
                }
                File apk = new File(getCacheDir(), "credixcel-control.apk");
                setInstallUi(true, "Preparando instalación...\n1/5 Leyendo el APK desde el selector de archivos.");
                long total = 0;
                try (InputStream in = getContentResolver().openInputStream(apkUri);
                     OutputStream out = new FileOutputStream(apk)) {
                    if (in == null) throw new IOException("Android no pudo abrir el archivo seleccionado.");
                    byte[] buffer = new byte[8192];
                    int n;
                    while ((n = in.read(buffer)) != -1) {
                        total += n;
                        if (total > 35L * 1024 * 1024) throw new IOException("El APK supera el límite permitido de 35 MB.");
                        out.write(buffer, 0, n);
                    }
                }
                if (total == 0) throw new IOException("El archivo seleccionado está vacío.");
                setInstallUi(true, "Preparando instalación...\n2/5 Validando paquete, versión y firma (" + (total / 1024) + " KB).");
                android.content.pm.PackageInfo info = getPackageManager().getPackageArchiveInfo(
                        apk.getAbsolutePath(), android.content.pm.PackageManager.GET_SIGNING_CERTIFICATES);
                if (info == null || !"com.credixcel.control".equals(info.packageName)) {
                    throw new SecurityException("El archivo no es el paquete com.credixcel.control.");
                }
                if (!"1.4.1".equals(info.versionName) || info.getLongVersionCode() != 42L) {
                    throw new SecurityException("Se requiere CREDIXCEL 1.4.1 (código 42). Encontrado: "
                            + info.versionName + " / " + info.getLongVersionCode());
                }
                if (info.signingInfo == null || info.signingInfo.getApkContentsSigners().length == 0) {
                    throw new SecurityException("No se pudo verificar el certificado de firma.");
                }
                String signerHash = sha256(info.signingInfo.getApkContentsSigners()[0].toByteArray());
                if (!"23fdf14c6a592c82b6e035125581b5a3872d309d262ebc2ae2f62bbeacea051f".equalsIgnoreCase(signerHash)) {
                    throw new SecurityException("La firma no coincide con el APK CREDIXCEL 1.4.1 aprobado para esta prueba.");
                }
                apkHash = sha256(apk);
                report("APK_DOWNLOADING", targetModel, androidVersion);

                setInstallUi(true, "Preparando instalación...\\n3/5 Transfiriendo APK verificado al equipo por ADB.");
                final String remoteApk = "/data/local/tmp/credixcel-control.apk";
                AdbStream stream = adb.openStream("shell:cat > " + remoteApk);
                long sent = 0;
                try (InputStream in = new FileInputStream(apk);
                     OutputStream remote = stream.openOutputStream()) {
                    byte[] buffer = new byte[32 * 1024];
                    int n;
                    while ((n = in.read(buffer)) != -1) {
                        remote.write(buffer, 0, n);
                        sent += n;
                        final long progress = sent;
                        final long fileSize = total;
                        runOnUiThread(() -> log("Transfiriendo APK binario por ADB... "
                                + (progress * 100 / fileSize) + "% (" + (progress / 1024)
                                + " / " + (fileSize / 1024) + " KB)."));
                    }
                    remote.flush();
                }

                // Never invoke Package Manager until the remote file is proven byte-for-byte
                // identical to the locally validated APK.
                setInstallUi(true, "Preparando instalación...\\nVerificando integridad del archivo transferido.");
                String remoteSizeText = shell("wc -c < " + remoteApk).trim();
                long remoteSize;
                try {
                    remoteSize = Long.parseLong(remoteSizeText);
                } catch (NumberFormatException badSize) {
                    throw new IOException("No se pudo comprobar el tamaño del APK remoto: " + remoteSizeText, badSize);
                }
                if (remoteSize != total) {
                    throw new IOException("Transferencia incompleta: APK local " + total
                            + " bytes; APK remoto " + remoteSize + " bytes. No se ejecutó la instalación.");
                }
                String remoteDigestOutput = shell("sha256sum " + remoteApk).trim();
                String remoteDigest = remoteDigestOutput.isEmpty() ? "" : remoteDigestOutput.split("\\s+")[0];
                if (!apkHash.equalsIgnoreCase(remoteDigest)) {
                    throw new IOException("El SHA-256 del APK remoto no coincide. Local: " + apkHash
                            + " / remoto: " + remoteDigest + ". No se ejecutó la instalación.");
                }
                setInstallUi(true, "Preparando instalación...\n4/5 Android está instalando el paquete.");
                String result = shell("pm install -r /data/local/tmp/credixcel-control.apk");
                if (!result.contains("Success")) {
                    throw new IOException("Android no confirmó la instalación: " + result);
                }
                setInstallUi(true, "Preparando instalación...\n5/5 Verificando el paquete instalado en Android.");
                String path = shell("pm path com.credixcel.control");
                if (!path.contains("package:")) throw new IOException("Android no encuentra el paquete después de instalar.");
                String installedVersion = shell("dumpsys package com.credixcel.control | grep -m 1 versionName");
                report("APK_INSTALLED", targetModel, androidVersion);
                setInstallUi(false, "INSTALACIÓN CONFIRMADA POR ANDROID.\nVersión: " + info.versionName
                        + "\n" + installedVersion.trim() + "\nSHA-256: " + apkHash
                        + "\n\nEl paquete está presente. El paso 4 sigue requiriendo confirmación explícita.");
            } catch (Exception e) {
                setInstallUi(false, "No se completó la instalación. La sesión se conserva para revisar y reintentar.\n\n"
                        + describeException(e));
            }
        });
    }

    private void confirmSetDeviceOwner() {
        new AlertDialog.Builder(this)
                .setTitle("Confirmar Device Owner")
                .setMessage("Esta operación modifica la administración del equipo Android conectado. Solo funcionará si Android permite el aprovisionamiento y no existe otro Device Owner. No realiza un restablecimiento de fábrica. ¿Deseas continuar?")
                .setNegativeButton("Cancelar", null)
                .setPositiveButton("Establecer", (dialog, which) -> setDeviceOwner())
                .show();
    }

    private void setDeviceOwner() {
        worker.execute(() -> {
            try {
                if (adb == null || !adb.isConnected()) throw new IllegalStateException("No hay conexión ADB activa.");
                String owners = shell("dpm list-owners");
                if (owners.contains("com.credixcel.control")) {
                    report("VERIFIED", targetModel, androidVersion);
                    log("CREDIXCEL ya aparece como Device Owner.\n" + owners);
                    return;
                }
                String normalized = owners.toLowerCase(java.util.Locale.ROOT);
                if (!normalized.contains("no owners") && !normalized.contains("no device owners") &&
                        !owners.trim().isEmpty()) {
                    throw new SecurityException("Android muestra otro propietario o un estado no vacío. No se ejecutó set-device-owner.\n" + owners);
                }
                String installed = shell("pm path com.credixcel.control");
                if (!installed.contains("package:")) throw new IllegalStateException("Instala primero el APK CREDIXCEL.");
                String result = shell("dpm set-device-owner --user 0 com.credixcel.control/.device.CredixcelDeviceAdminReceiver");
                String verify = shell("dpm list-owners");
                if (!verify.contains("com.credixcel.control")) {
                    throw new IllegalStateException("Android no confirmó CREDIXCEL como propietario.\nComando: " + result + "\nVerificación: " + verify);
                }
                report("OWNER_SET", targetModel, androidVersion);
                report("VERIFIED", targetModel, androidVersion);
                log("ENROLAMIENTO VERIFICADO.\n" + verify + "\n\nEl equipo ya aparece automáticamente en el panel como ACTIVO y Device Owner confirmado. Agrega allí los datos del cliente y los IMEI.");
            } catch (Exception e) {
                fail("No se pudo establecer/verificar Device Owner: " + e.getMessage());
            }
        });
    }

    private String shell(String command) throws Exception {
        AdbStream stream = adb.openStream("shell:" + command);
        // libadb-android 3.1.1 can throw IOException("Stream closed.") after
        // the peer has delivered the complete short command output and sent CLSE.
        // Read directly from AdbStream and treat only that exact close as EOF.
        // Any other I/O exception remains a real failure.
        try (ByteArrayOutputStream out = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[4096];
            while (true) {
                final int n;
                try {
                    n = stream.read(buffer, 0, buffer.length);
                } catch (IOException e) {
                    String message = e.getMessage();
                    if (message != null && (message.equalsIgnoreCase("Stream closed.")
                            || message.equalsIgnoreCase("Stream closed"))) {
                        break;
                    }
                    throw new IOException("Error leyendo respuesta ADB para '" + command + "': "
                            + describeException(e), e);
                }
                if (n < 0) break;
                if (n > 0) out.write(buffer, 0, n);
            }
            return out.toString(StandardCharsets.UTF_8.name());
        }
    }

    private void report(String status, String model, String version) throws Exception {
        String base = serverValue.replaceAll("/+$", "");
        if (!base.startsWith("https://")) throw new SecurityException("El servidor de enrolamiento debe usar HTTPS.");
        JSONObject body = new JSONObject();
        body.put("status", status);
        body.put("targetModel", model);
        body.put("androidVersion", version);
        body.put("apkSha256", apkHash);
        body.put("result", status);
        if (sessionIdValue.isEmpty() || sessionTokenValue.isEmpty()) throw new IllegalStateException("No existe una sesión interna de enrolamiento.");
        HttpURLConnection connection = (HttpURLConnection) new URL(
                base + "/api/enrollment/sessions/" + sessionIdValue + "/status").openConnection();
        connection.setRequestMethod("POST");
        connection.setConnectTimeout(10000);
        connection.setReadTimeout(10000);
        connection.setDoOutput(true);
        connection.setRequestProperty("Authorization", "Bearer " + sessionTokenValue);
        connection.setRequestProperty("Content-Type", "application/json");
        try (OutputStream out = connection.getOutputStream()) {
            out.write(body.toString().getBytes(StandardCharsets.UTF_8));
        }
        try {
            int code = connection.getResponseCode();
            if (code < 200 || code >= 300) {
                String response = "";
                InputStream error = connection.getErrorStream();
                if (error != null) {
                    try (InputStream in = error; ByteArrayOutputStream bytes = new ByteArrayOutputStream()) {
                        byte[] buffer = new byte[1024]; int count;
                        while ((count = in.read(buffer)) != -1) bytes.write(buffer, 0, count);
                        response = bytes.toString(StandardCharsets.UTF_8.name());
                    } catch (Exception ignored) {}
                }
                throw new IOException("Panel HTTP " + code + (response.isEmpty() ? "" : ": " + response));
            }
        } finally {
            connection.disconnect();
        }
    }

    private String describeException(Throwable error) {
        StringBuilder detail = new StringBuilder();
        Throwable current = error;
        int depth = 0;
        while (current != null && depth++ < 6) {
            if (detail.length() > 0) detail.append("\nCausa: ");
            detail.append(current.getClass().getSimpleName());
            if (current.getMessage() != null && !current.getMessage().trim().isEmpty()) {
                detail.append(": ").append(current.getMessage());
            }
            current = current.getCause();
        }
        return detail.toString();
    }

    private void adminLogin() {
        final String password = value(adminPassword);
        serverValue = value(server);
        worker.execute(() -> {
            try {
                if (password.isEmpty()) throw new IllegalArgumentException("Introduce la contraseña de administrador.");
                JSONObject body = new JSONObject();
                body.put("username", "admin");
                body.put("password", password);
                JSONObject response = postJson("/api/admin/login", body, null);
                adminToken = response.getString("token");
                runOnUiThread(() -> {
                    adminPassword.setText("");
                    log("Sesión administrativa iniciada.\nAhora busca el equipo, empareja ADB e instala CREDIXCEL 1.4.1.");
                });
            } catch (Exception e) { fail("No se pudo iniciar sesión: " + describeException(e)); }
        });
    }

    private void createNewEnrollmentSession() throws Exception {
        if (sessionIdValue.isEmpty() || sessionTokenValue.isEmpty()) {
            JSONObject response = postJson("/api/admin/adb-enrollment/start", new JSONObject(), adminToken);
            sessionIdValue = response.getString("sessionId");
            sessionTokenValue = response.getString("agentToken");
        }
    }

    private JSONObject postJson(String path, JSONObject body, String bearer) throws Exception {
        String base = serverValue.replaceAll("/+$", "");
        if (!base.startsWith("https://")) throw new SecurityException("El servidor debe usar HTTPS.");
        HttpURLConnection connection = (HttpURLConnection) new URL(base + path).openConnection();
        connection.setRequestMethod("POST");
        connection.setConnectTimeout(15000);
        connection.setReadTimeout(15000);
        connection.setDoOutput(true);
        connection.setRequestProperty("Content-Type", "application/json");
        if (bearer != null && !bearer.isEmpty()) connection.setRequestProperty("Authorization", "Bearer " + bearer);
        try (OutputStream out = connection.getOutputStream()) {
            out.write(body.toString().getBytes(StandardCharsets.UTF_8));
        }
        try {
            int code = connection.getResponseCode();
            InputStream stream = code >= 200 && code < 300 ? connection.getInputStream() : connection.getErrorStream();
            String response;
            try (InputStream in = stream; ByteArrayOutputStream bytes = new ByteArrayOutputStream()) {
                if (in == null) throw new IOException("Respuesta vacía del servidor (HTTP " + code + ").");
                byte[] buffer = new byte[2048]; int n;
                while ((n = in.read(buffer)) != -1) bytes.write(buffer, 0, n);
                response = bytes.toString(StandardCharsets.UTF_8.name());
            }
            if (code < 200 || code >= 300) throw new IOException("Servidor HTTP " + code + ": " + response);
            return new JSONObject(response);
        } finally { connection.disconnect(); }
    }

    private void fail(String message) {
        // ADB/network failures are retryable. Do not mark the panel session FAILED:
        // terminal failure would prevent a fresh pairing attempt on the same session.
        log("No se completó la operación. La sesión del panel se conserva para reintentar.\n\n" + message);
    }

    private static String sha256(byte[] bytes) throws Exception {
        byte[] digest = MessageDigest.getInstance("SHA-256").digest(bytes);
        StringBuilder out = new StringBuilder();
        for (byte b : digest) out.append(String.format("%02x", b));
        return out.toString();
    }

    private static String sha256(File file) throws Exception {
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        try (InputStream in = new FileInputStream(file)) {
            byte[] b = new byte[8192]; int n;
            while ((n = in.read(b)) != -1) digest.update(b, 0, n);
        }
        StringBuilder out = new StringBuilder();
        for (byte b : digest.digest()) out.append(String.format("%02x", b));
        return out.toString();
    }

    private static byte[] readAll(InputStream input) throws IOException {
        try (InputStream in = input; ByteArrayOutputStream out = new ByteArrayOutputStream()) {
            byte[] b = new byte[8192]; int n;
            while ((n = in.read(b)) != -1) out.write(b, 0, n);
            return out.toByteArray();
        }
    }

    @Override protected void onActivityResult(int requestCode, int resultCode, @Nullable Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == PICK_APK && resultCode == Activity.RESULT_OK && data != null) {
            apkUri = data.getData();
            log("APK seleccionado: " + apkUri);
        }
    }

    @Override protected void onDestroy() {
        worker.shutdownNow();
        if (adb != null) try { adb.disconnect(); } catch (Exception ignored) {}
        super.onDestroy();
    }
}

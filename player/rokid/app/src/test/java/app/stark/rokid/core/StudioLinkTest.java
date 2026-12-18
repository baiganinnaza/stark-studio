package app.stark.rokid.core;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.fail;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.CopyOnWriteArrayList;

import com.google.zxing.BarcodeFormat;
import com.google.zxing.EncodeHintType;
import com.google.zxing.common.BitMatrix;
import com.google.zxing.qrcode.QRCodeWriter;
import com.google.zxing.qrcode.decoder.ErrorCorrectionLevel;

import org.junit.After;
import org.junit.Assume;
import org.junit.Test;

/** Stark Link v1 со стороны очков: QR Studio, сопряжение по кабелю, опрос и загрузка пакета. */
public class StudioLinkTest {
    static final String TOKEN = "Abc_DEF-123456789xyzQWER";

    // ---------- поддельная Studio (протокол из spec/stark-link-v1.md) ----------

    private ServerSocket server;
    private volatile byte[] blob;
    private volatile int version;
    private volatile boolean corrupt;
    private final List<String> devices = new CopyOnWriteArrayList<>();

    /** Минимальный HTTP/1.1 (в android.jar нет com.sun.net.httpserver): запрос — ответ — закрыть. */
    private String startStudio() throws IOException {
        server = new ServerSocket(0, 16, InetAddress.getByName("127.0.0.1"));
        Thread t = new Thread(() -> {
            while (!server.isClosed()) {
                try (Socket s = server.accept()) {
                    handle(s);
                } catch (IOException ignored) {
                }
            }
        }, "fake-studio");
        t.setDaemon(true);
        t.start();
        return "http://127.0.0.1:" + server.getLocalPort();
    }

    @After
    public void stopStudio() throws IOException {
        if (server != null) server.close();
    }

    private void handle(Socket s) throws IOException {
        BufferedReader in = new BufferedReader(new InputStreamReader(s.getInputStream(), StandardCharsets.ISO_8859_1));
        String line = in.readLine();
        if (line == null) return;
        String path = line.split(" ")[1];
        Map<String, String> headers = new HashMap<>();
        for (String h; (h = in.readLine()) != null && !h.isEmpty(); ) {
            int c = h.indexOf(':');
            if (c > 0) headers.put(h.substring(0, c).trim().toLowerCase(Locale.ROOT), h.substring(c + 1).trim());
        }
        OutputStream out = s.getOutputStream();
        String dev = headers.get("x-stark-device");
        if (dev != null) devices.add(dev);
        if (!TOKEN.equals(headers.get("x-stark-token"))) {
            send(out, 403, "{\"error\":\"bad_token\"}".getBytes(StandardCharsets.UTF_8), null);
            return;
        }
        byte[] b = blob;
        if (path.equals("/api/v1/current")) {
            String pkg = b == null ? "null" : "{\"id\":\"gearbox-1\",\"name\":\"Редуктор\",\"version\":" + version + ",\"sha256\":\""
                    + StudioLink.sha256(b) + "\",\"size\":" + b.length + ",\"steps\":8,\"sentAt\":\"2026-12-18T10:00:00\"}";
            send(out, 200, ("{\"app\":\"stark-studio\",\"protocol\":1,\"package\":" + pkg + "}").getBytes(StandardCharsets.UTF_8), null);
        } else if (path.equals("/api/v1/current.stark")) {
            if (b == null) {
                send(out, 404, "{\"error\":\"no_package\"}".getBytes(StandardCharsets.UTF_8), null);
                return;
            }
            byte[] body = corrupt ? Arrays.copyOf(b, b.length - 1) : b;
            send(out, 200, body, new String[] {StudioLink.sha256(b), String.valueOf(version)});
        } else {
            send(out, 404, new byte[0], null);
        }
    }

    private static void send(OutputStream out, int code, byte[] body, String[] meta) throws IOException {
        StringBuilder h = new StringBuilder("HTTP/1.1 " + code + " X\r\nConnection: close\r\nContent-Length: " + body.length + "\r\n");
        if (meta != null) h.append("X-Stark-Sha256: ").append(meta[0]).append("\r\nX-Stark-Version: ").append(meta[1]).append("\r\n");
        out.write(h.append("\r\n").toString().getBytes(StandardCharsets.ISO_8859_1));
        out.write(body);
        out.flush();
    }

    static int freePort() throws IOException {
        try (ServerSocket s = new ServerSocket(0)) {
            return s.getLocalPort();
        }
    }

    // ---------- сопряжение ----------

    @Test
    public void parsesStudioQr() {
        StudioLink.Pairing p = StudioLink.parse("http://192.168.1.10:8041/s/" + TOKEN);
        assertNotNull(p);
        assertEquals(List.of("http://192.168.1.10:8041"), p.urls);
        assertEquals(TOKEN, p.token);
        assertEquals("192.168.1.10", p.host());

        // ссылка для телефона / Beam Pro (кнопка на странице сопряжения)
        p = StudioLink.parse("stark://link?u=http%3A%2F%2F10.0.0.5%3A8041&t=" + TOKEN);
        assertNotNull(p);
        assertEquals("http://10.0.0.5:8041", p.urls.get(0));

        // метка листа, чужие ссылки, адреса с путём и короткие токены отклоняются
        assertNull(StudioLink.parse(Marker.DEFAULT_TEXT));
        assertNull(StudioLink.parse("https://example.com/"));
        assertNull(StudioLink.parse("http://192.168.1.10:8041/s/short"));
        assertNull(StudioLink.parse("http://192.168.1.10:8041/x/" + TOKEN));
        assertNull(StudioLink.parse("stark://link?u=http%3A%2F%2Fh%2Fpath&t=" + TOKEN));
        assertNull(StudioLink.parse("stark://link?u=file%3A%2F%2F%2Fetc&t=" + TOKEN));
        assertNull(StudioLink.parse(null));
    }

    @Test
    public void linkFileFromStudioUsb() {
        // то, что кладёт device.push_link: все адреса компьютера и токен
        StudioLink.Pairing p = StudioLink.Pairing.fromJson(
                "{\"urls\":[\"http://192.168.1.10:8041\",\"http://172.17.0.1:8041/\",\"ftp://x\"],\"token\":\"" + TOKEN + "\",\"protocol\":1}");
        assertNotNull(p);
        assertEquals(List.of("http://192.168.1.10:8041", "http://172.17.0.1:8041"), p.urls);
        assertEquals(p, StudioLink.Pairing.fromJson(p.toJson()));      // хранится в настройках как JSON
        assertNull(StudioLink.Pairing.fromJson("{\"urls\":[],\"token\":\"" + TOKEN + "\"}"));
        assertNull(StudioLink.Pairing.fromJson("{\"urls\":[\"http://h:1\"],\"token\":\"x\"}"));
        assertNull(StudioLink.Pairing.fromJson("не json"));
    }

    /** QR с экрана Studio в кадре камеры читается тем же детектором, что и метка листа. */
    @Test
    public void glassesCameraReadsStudioQr() throws Exception {
        String url = "http://192.168.100.123:8041/s/" + TOKEN;
        QRCodeWriter w = new QRCodeWriter();
        BitMatrix m = w.encode(url, BarcodeFormat.QR_CODE, 0, 0,
                java.util.Map.of(EncodeHintType.ERROR_CORRECTION, ErrorCorrectionLevel.M, EncodeHintType.MARGIN, 4));
        int W = 640, H = 480, px = 4;
        byte[] luma = new byte[W * H];
        Arrays.fill(luma, (byte) 90);                      // тёмный стол вокруг монитора
        int x0 = (W - m.getWidth() * px) / 2, y0 = (H - m.getHeight() * px) / 2;
        for (int y = 0; y < m.getHeight() * px; y++)
            for (int x = 0; x < m.getWidth() * px; x++)
                luma[(y0 + y) * W + x0 + x] = (byte) (m.get(x / px, y / px) ? 20 : 235);
        Marker.Detection d = Marker.detect(luma, W, H);
        assertNotNull("QR Studio не прочитан", d);
        assertNull(Marker.parse(d.text));                  // не метка листа: режим «на листе» его игнорирует
        StudioLink.Pairing p = StudioLink.parse(d.text);
        assertNotNull(p);
        assertEquals("http://192.168.100.123:8041", p.urls.get(0));
    }

    // ---------- опрос и загрузка ----------

    @Test
    public void pollsAndDownloadsPackage() throws Exception {
        String base = startStudio();
        StudioLink.Client c = new StudioLink.Client(new StudioLink.Pairing(List.of(base), TOKEN), "Rokid RG-glasses");
        StudioLink.Current cur = c.current();
        assertEquals(1, cur.protocol);
        assertNull(cur.pkg);                               // в Studio ещё ничего не отправлено

        blob = Files.readAllBytes(Paths.get(System.getProperty("stark.sample")));
        version = 3;
        cur = c.current();
        assertEquals("gearbox-1", cur.pkg.id);
        assertEquals("Редуктор", cur.pkg.name);
        assertEquals(3, cur.pkg.version);
        assertEquals(StudioLink.sha256(blob), cur.pkg.sha256);
        StudioLink.Download d = c.download();
        assertArrayEquals(blob, d.data);
        assertEquals(cur.pkg.sha256, d.sha256);
        assertEquals(3, d.version);
        StarkPackage.read(d.data, d.sha256);               // это настоящий пакет, он открывается
        assertTrue(devices.contains("Rokid RG-glasses"));  // Studio видит, какие очки на связи

        corrupt = true;                                    // байты не сошлись с заголовком Studio
        try {
            c.download();
            fail();
        } catch (IOException e) {
            assertTrue(e.getMessage().contains("контрольная сумма"));
        }
    }

    @Test
    public void triesEveryAddressAndKeepsTheWorkingOne() throws Exception {
        String dead = "http://127.0.0.1:" + freePort();     // например, адрес docker-моста
        String base = startStudio();
        StudioLink.Client c = new StudioLink.Client(new StudioLink.Pairing(List.of(dead, base), TOKEN), "Rokid");
        assertNull(c.current().pkg);
        assertEquals(base, c.base());
    }

    @Test
    public void revokedTokenIsFatal() throws Exception {
        String base = startStudio();
        StudioLink.Client c = new StudioLink.Client(new StudioLink.Pairing(List.of(base), "Zzzzzzzzzzzzzzzzzzzzzzzz"), "Rokid");
        try {
            c.current();
            fail();
        } catch (StudioLink.FatalException e) {
            assertTrue(e.getMessage().contains("подключите Wi‑Fi заново"));
        }
    }

    @Test
    public void newerProtocolAsksToUpdate() throws Exception {
        try {
            StudioLink.Current c = StudioLink.parseCurrent("{\"app\":\"stark-studio\",\"protocol\":2,\"package\":null}");
            assertEquals(2, c.protocol);
        } catch (IOException e) {
            fail(e.toString());
        }
        try {
            StudioLink.parseCurrent("{\"app\":\"other\"}");
            fail();
        } catch (IOException expected) {
        }
    }

    /**
     * Против настоящей Stark Studio (не в обычном прогоне): -Dstark.linkPair=http://<ip>:8041/s/<token>
     * — очки скачивают пакет, отправленный кнопкой «На очки», и открывают его.
     */
    @Test
    public void liveStudio() throws Exception {
        String pair = System.getProperty("stark.linkPair", "");
        Assume.assumeFalse(pair.isEmpty());
        StudioLink.Pairing p = StudioLink.parse(pair);
        assertNotNull(p);
        StudioLink.Client c = new StudioLink.Client(p, "JVM test");
        StudioLink.Current cur = c.current();
        assertNotNull("в Studio ничего не отправлено на очки", cur.pkg);
        StudioLink.Download d = c.download();
        StarkPackage pkg = StarkPackage.read(d.data, d.sha256);
        System.out.println("live: v" + d.version + " " + pkg.productName + ", шагов " + pkg.steps.size() + ", " + d.data.length + " байт");
    }
}

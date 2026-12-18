package app.stark.rokid.core;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URI;
import java.net.URISyntaxException;
import java.net.URL;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.regex.Pattern;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Stark Link v1 (spec/stark-link-v1.md): очки сами забирают пакет из Stark Studio по Wi‑Fi.
 *
 * Studio поднимает в локальной сети сервер (порт 8041), который отдаёт только пакет, отправленный
 * кнопкой «На очки», и только по токену. Токен и адрес попадают на очки через QR-код на экране Studio
 * ({@link #parse}) или файлом inbox/link.json, который Studio кладёт при отправке по кабелю
 * ({@link Pairing#fromJson}). Без Android-классов: проверяется в JVM-тестах против поддельной Studio.
 */
public final class StudioLink {
    public static final int PROTOCOL = 1;
    public static final long MAX_PACKAGE = 160L << 20;
    static final int CONNECT_MS = 2500, READ_MS = 8000, DOWNLOAD_READ_MS = 30000;
    private static final Pattern TOKEN = Pattern.compile("[A-Za-z0-9_-]{16,64}");

    private StudioLink() {
    }

    // ---------- сопряжение ----------

    /** Адреса Studio (по порядку предпочтения, вида http://host:port) и токен доступа. */
    public static final class Pairing {
        public final List<String> urls;
        public final String token;

        public Pairing(List<String> urls, String token) {
            this.urls = Collections.unmodifiableList(new ArrayList<>(urls));
            this.token = token;
        }

        /** Хост первого адреса для сообщений («подключено к 192.168.1.10»). */
        public String host() {
            try {
                return new URI(urls.get(0)).getHost();
            } catch (URISyntaxException e) {
                return urls.get(0);
            }
        }

        public String toJson() {
            try {
                return new JSONObject().put("urls", new JSONArray(urls)).put("token", token).put("protocol", PROTOCOL).toString();
            } catch (JSONException e) {
                throw new IllegalStateException(e);
            }
        }

        /** inbox/link.json от Studio ({urls, token, protocol}) или сохранённое сопряжение; null, если не годится. */
        public static Pairing fromJson(String json) {
            try {
                JSONObject j = new JSONObject(json);
                String token = j.optString("token", "");
                JSONArray a = j.optJSONArray("urls");
                List<String> urls = new ArrayList<>();
                for (int i = 0; a != null && i < a.length(); i++) {
                    String u = base(a.optString(i, ""));
                    if (u != null && !urls.contains(u)) urls.add(u);
                }
                return urls.isEmpty() || !TOKEN.matcher(token).matches() ? null : new Pairing(urls, token);
            } catch (JSONException e) {
                return null;
            }
        }

        @Override
        public boolean equals(Object o) {
            return o instanceof Pairing && ((Pairing) o).urls.equals(urls) && ((Pairing) o).token.equals(token);
        }

        @Override
        public int hashCode() {
            return urls.hashCode() * 31 + token.hashCode();
        }
    }

    /**
     * Текст QR-кода Studio: страница сопряжения {@code http://<ip>:8041/s/<token>} или
     * {@code stark://link?u=<адрес>&t=<token>}. null, если это не QR Studio (например, метка листа).
     */
    public static Pairing parse(String text) {
        if (text == null) return null;
        text = text.trim();
        try {
            URI u = new URI(text);
            String scheme = u.getScheme() == null ? "" : u.getScheme().toLowerCase();
            if (scheme.equals("http") || scheme.equals("https")) {
                String path = u.getRawPath() == null ? "" : u.getRawPath();
                if (!path.startsWith("/s/")) return null;
                String token = path.substring(3);
                if (token.endsWith("/")) token = token.substring(0, token.length() - 1);
                String b = base(scheme + "://" + u.getRawAuthority());
                return b != null && TOKEN.matcher(token).matches() ? new Pairing(Collections.singletonList(b), token) : null;
            }
            if (scheme.equals("stark") && "link".equalsIgnoreCase(u.getHost()) && u.getRawQuery() != null) {
                String b = null, token = null;
                for (String kv : u.getRawQuery().split("&")) {
                    int eq = kv.indexOf('=');
                    if (eq < 0) continue;
                    String v = URLDecoder.decode(kv.substring(eq + 1), "UTF-8");
                    if (kv.startsWith("u=")) b = base(v);
                    else if (kv.startsWith("t=")) token = v;
                }
                return b != null && token != null && TOKEN.matcher(token).matches() ? new Pairing(Collections.singletonList(b), token) : null;
            }
        } catch (URISyntaxException | IOException | IllegalArgumentException e) {
            return null;
        }
        return null;
    }

    /** Нормализовать адрес Studio: только http(s)://host[:port] без пути; иначе null. */
    static String base(String s) {
        try {
            URI u = new URI(s.trim());
            String scheme = u.getScheme() == null ? "" : u.getScheme().toLowerCase();
            if (!scheme.equals("http") && !scheme.equals("https")) return null;
            if (u.getHost() == null || u.getRawUserInfo() != null || u.getRawQuery() != null || u.getRawFragment() != null) return null;
            String path = u.getRawPath();
            if (path != null && !path.isEmpty() && !path.equals("/")) return null;
            return scheme + "://" + u.getHost() + (u.getPort() > 0 ? ":" + u.getPort() : "");
        } catch (URISyntaxException e) {
            return null;
        }
    }

    // ---------- ответы Studio ----------

    /** Пакет, который сейчас «на очках» в Studio. */
    public static final class Package {
        public final String id, name, sha256;
        public final int version, steps;
        public final long size;

        Package(JSONObject j) {
            id = j.optString("id", "package");
            name = j.optString("name", "");
            sha256 = j.optString("sha256", "").toLowerCase();
            version = j.optInt("version", 0);
            steps = j.optInt("steps", 0);
            size = j.optLong("size", 0);
        }
    }

    /** GET /api/v1/current: версия протокола и текущий пакет (null — ещё ничего не отправлено). */
    public static final class Current {
        public final int protocol;
        public final Package pkg;

        Current(int protocol, Package pkg) {
            this.protocol = protocol;
            this.pkg = pkg;
        }
    }

    public static Current parseCurrent(String json) throws IOException {
        try {
            JSONObject j = new JSONObject(json);
            if (!"stark-studio".equals(j.optString("app"))) throw new IOException("Это не Stark Studio");
            JSONObject p = j.optJSONObject("package");
            Package pkg = p != null ? new Package(p) : null;
            if (pkg != null && !pkg.sha256.matches("[0-9a-f]{64}")) throw new IOException("Studio прислала пакет без контрольной суммы");
            return new Current(j.optInt("protocol", 0), pkg);
        } catch (JSONException e) {
            throw new IOException("Непонятный ответ Studio: " + e.getMessage());
        }
    }

    /** Ошибка, которую повтором не исправить: токен отозван («Новый QR» в Studio) или протокол новее нашего. */
    public static final class FatalException extends IOException {
        public FatalException(String message) {
            super(message);
        }
    }

    /** Скачанный пакет: байты и их SHA-256 (совпадает с заголовком Studio). */
    public static final class Download {
        public final byte[] data;
        public final String sha256;
        public final int version;

        Download(byte[] data, String sha256, int version) {
            this.data = data;
            this.sha256 = sha256;
            this.version = version;
        }
    }

    // ---------- клиент ----------

    /**
     * HTTP-клиент одной пары «очки — Studio». Адресов может быть несколько (Studio не знает, в какой
     * сети очки): клиент перебирает их и держится за первый ответивший. Не потокобезопасен.
     */
    public static final class Client {
        public final Pairing pairing;
        private final String device;
        private int index;

        public Client(Pairing pairing, String device) {
            this.pairing = pairing;
            this.device = device == null ? "" : device.replaceAll("[^\\x20-\\x7e]", "").trim();
        }

        /** Адрес Studio, который ответил последним. */
        public String base() {
            return pairing.urls.get(index);
        }

        public Current current() throws IOException {
            IOException last = null;
            for (int k = 0; k < pairing.urls.size(); k++) {
                int i = (index + k) % pairing.urls.size();
                try {
                    Current c = parseCurrent(new String(get(pairing.urls.get(i) + "/api/v1/current", READ_MS, null), StandardCharsets.UTF_8));
                    index = i;
                    if (c.protocol > PROTOCOL) throw new FatalException("Studio новее этой версии Stark: обновите приложение на очках");
                    return c;
                } catch (FatalException e) {
                    index = i;
                    throw e;
                } catch (IOException e) {
                    last = e;
                }
            }
            throw last != null ? last : new IOException("Нет адреса Studio");
        }

        /** Скачать текущий пакет и проверить SHA-256 по заголовку Studio. */
        public Download download() throws IOException {
            String[] meta = new String[2];
            byte[] data = get(base() + "/api/v1/current.stark", DOWNLOAD_READ_MS, meta);
            String sha = sha256(data);
            if (meta[0] == null || !meta[0].equalsIgnoreCase(sha))
                throw new IOException("Пакет пришёл повреждённым (контрольная сумма не совпала)");
            int version = 0;
            try {
                version = meta[1] == null ? 0 : Integer.parseInt(meta[1]);
            } catch (NumberFormatException ignored) {
            }
            return new Download(data, sha, version);
        }

        /** meta (если не null): [0] = X-Stark-Sha256, [1] = X-Stark-Version. */
        private byte[] get(String url, int readMs, String[] meta) throws IOException {
            HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
            c.setConnectTimeout(CONNECT_MS);
            c.setReadTimeout(readMs);
            c.setUseCaches(false);
            c.setInstanceFollowRedirects(false);
            c.setRequestProperty("X-Stark-Token", pairing.token);
            if (!device.isEmpty()) c.setRequestProperty("X-Stark-Device", device);
            try {
                int code = c.getResponseCode();
                if (code == 403) throw new FatalException("Studio не узнаёт очки (сделан новый QR?): подключите Wi‑Fi заново");
                if (code == 404) throw new IOException("В Studio ещё ничего не отправлено на очки");
                if (code != 200) throw new IOException("Studio ответила " + code);
                long len = c.getContentLengthLong();
                if (len > MAX_PACKAGE) throw new IOException("Пакет больше допустимого размера");
                if (meta != null) {
                    meta[0] = c.getHeaderField("X-Stark-Sha256");
                    meta[1] = c.getHeaderField("X-Stark-Version");
                }
                try (InputStream in = c.getInputStream()) {
                    return readAll(in, MAX_PACKAGE);
                }
            } finally {
                c.disconnect();
            }
        }
    }

    static byte[] readAll(InputStream in, long max) throws IOException {
        ByteArrayOutputStream b = new ByteArrayOutputStream();
        byte[] buf = new byte[1 << 16];
        for (int n; (n = in.read(buf)) > 0; ) {
            b.write(buf, 0, n);
            if (b.size() > max) throw new IOException("Пакет больше допустимого размера");
        }
        return b.toByteArray();
    }

    public static String sha256(byte[] data) {
        try {
            byte[] d = MessageDigest.getInstance("SHA-256").digest(data);
            StringBuilder s = new StringBuilder();
            for (byte x : d) s.append(String.format("%02x", x));
            return s.toString();
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }
}

package app.stark.rokid;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Build;
import android.util.Log;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import app.stark.rokid.core.StarkFormatException;
import app.stark.rokid.core.StarkPackage;

/**
 * Пакеты на очках. Studio по USB-кабелю (adb push) кладёт в files/inbox/ файл X.stark, затем
 * сигнал current.json {file, sha256}. Приложение раз в секунду проверяет сигнал, открывает пакет
 * и пишет ответ в files/status.json: Studio читает его и понимает, что пакет открыт.
 * Своё состояние (шаг, настройки) хранится в SharedPreferences.
 */
final class PackageStore {
    static final String TAG = "StarkStore";
    static final String SAMPLE_ASSET = "gearbox_module.stark";
    static final long MAX_PACKAGE = 160L << 20;

    /** Что открыть: файл из inbox (с ожидаемым sha256) или встроенный образец. */
    static final class Source {
        final String file;      // null = образец из assets
        final String sha256;    // ожидаемая сумма из сигнала, null = не проверять

        Source(String file, String sha256) {
            this.file = file;
            this.sha256 = sha256;
        }

        boolean isSample() {
            return file == null;
        }

        String key() {
            return isSample() ? "asset:" + SAMPLE_ASSET : "inbox:" + file;
        }
    }

    private final Context ctx;
    private final SharedPreferences prefs;
    private final File root, inbox, signal, status;
    private long signalStamp = -1;

    PackageStore(Context ctx) {
        this.ctx = ctx.getApplicationContext();
        prefs = ctx.getSharedPreferences("stark", Context.MODE_PRIVATE);
        File ext = ctx.getExternalFilesDir(null);     // создаёт Android/data/app.stark.rokid/files
        root = ext != null ? ext : ctx.getFilesDir();
        inbox = new File(root, "inbox");
        if (!inbox.isDirectory() && !inbox.mkdirs()) Log.w(TAG, "не удалось создать " + inbox);
        signal = new File(inbox, "current.json");
        status = new File(root, "status.json");
    }

    // ---------- сигнал от Studio ----------

    /** Новый сигнал из Studio с прошлого вызова или null. Первый вызов отдаёт текущий сигнал. */
    Source pollSignal() {
        long stamp = signal.exists() ? signal.lastModified() ^ (signal.length() << 40) : 0;
        if (stamp == signalStamp) return null;
        signalStamp = stamp;
        if (stamp == 0) return null;
        try {
            JSONObject j = new JSONObject(new String(readFile(signal, 1 << 16), StandardCharsets.UTF_8));
            String f = j.optString("file", "");
            if (!f.matches("[A-Za-z0-9_.-]{1,80}\\.stark")) return null;
            return new Source(f, j.optString("sha256", ""));
        } catch (IOException | JSONException e) {
            Log.w(TAG, "сигнал не читается: " + e);
            return null;
        }
    }

    /** Источник, открытый в прошлый раз (или последний сигнал, или образец). */
    Source last() {
        String k = prefs.getString("source", null);
        if (k != null && k.startsWith("inbox:") && new File(inbox, k.substring(6)).isFile())
            return new Source(k.substring(6), prefs.getString("sourceSha", null));
        if ("asset:sample".equals(k) || ("asset:" + SAMPLE_ASSET).equals(k)) return new Source(null, null);
        return null;
    }

    // ---------- чтение пакета ----------

    StarkPackage open(Source s) throws IOException, StarkFormatException {
        byte[] data;
        if (s.isSample()) {
            try (InputStream in = ctx.getAssets().open(SAMPLE_ASSET)) {
                data = readAll(in, MAX_PACKAGE);
            }
        } else {
            File f = new File(inbox, s.file);
            if (!f.isFile()) throw new IOException("Нет файла " + s.file + " (Studio ещё передаёт?)");
            data = readFile(f, MAX_PACKAGE);
        }
        String sha = sha256(data);
        if (s.sha256 != null && !s.sha256.isEmpty() && !s.sha256.equalsIgnoreCase(sha))
            throw new StarkFormatException("Пакет пришёл повреждённым (контрольная сумма не совпала). Отправьте ещё раз.");
        return StarkPackage.read(data, sha);
    }

    /** Запомнить открытый источник и удалить старые пакеты из inbox. */
    void opened(Source s, StarkPackage p) {
        prefs.edit().putString("source", s.key()).putString("sourceSha", p.sha256).apply();
        File[] old = inbox.listFiles();
        for (int i = 0; old != null && i < old.length; i++) {
            String n = old[i].getName();
            if (n.equals("current.json") || (s.file != null && n.equals(s.file))) continue;
            if ((n.endsWith(".stark") || n.endsWith(".part")) && !old[i].delete()) Log.w(TAG, "не удалён " + n);
        }
    }

    // ---------- ответ для Studio ----------

    void writeStatus(StarkPackage p, String sha, int step, String error, int w, int h) {
        try {
            JSONObject j = new JSONObject();
            j.put("app", BuildConfig.VERSION_NAME);
            j.put("versionCode", BuildConfig.VERSION_CODE);
            j.put("sdk", Build.VERSION.SDK_INT);
            j.put("screen", new JSONArray().put(w).put(h));
            j.put("loadedSha", p != null ? p.sha256 : JSONObject.NULL);
            j.put("product", p != null ? p.productName : JSONObject.NULL);
            j.put("step", p != null ? step : JSONObject.NULL);
            j.put("steps", p != null ? p.steps.size() : JSONObject.NULL);
            j.put("requestSha", sha != null ? sha : JSONObject.NULL);
            j.put("error", error != null ? error : JSONObject.NULL);
            j.put("updatedAt", System.currentTimeMillis());
            File tmp = new File(root, "status.json.tmp");
            try (FileOutputStream o = new FileOutputStream(tmp)) {
                o.write(j.toString(1).getBytes(StandardCharsets.UTF_8));
            }
            if (!tmp.renameTo(status)) Log.w(TAG, "status.json не обновлён");
        } catch (IOException | JSONException e) {
            Log.w(TAG, "status.json: " + e);
        }
    }

    // ---------- настройки и прогресс ----------

    /** sha256 последнего обработанного сигнала Studio. */
    String handledSignal() {
        return prefs.getString("signalSha", "");
    }

    void setHandledSignal(String sha) {
        prefs.edit().putString("signalSha", sha == null ? "" : sha).apply();
    }

    int step(String sha) {
        return prefs.getInt("step." + sha, 0);
    }

    void setStep(String sha, int step) {
        prefs.edit().putInt("step." + sha, step).apply();
    }

    boolean flag(String k, boolean def) {
        return prefs.getBoolean(k, def);
    }

    void setFlag(String k, boolean v) {
        prefs.edit().putBoolean(k, v).apply();
    }

    float num(String k, float def) {
        return prefs.getFloat(k, def);
    }

    void setNum(String k, float v) {
        prefs.edit().putFloat(k, v).apply();
    }

    String lang() {
        return prefs.getString("lang", "ru");
    }

    void setLang(String l) {
        prefs.edit().putString("lang", l).apply();
    }

    // ---------- утилиты ----------

    static byte[] readFile(File f, long max) throws IOException {
        if (f.length() > max) throw new IOException("Недопустимый размер пакета: " + f.length() + " байт");
        try (InputStream in = new FileInputStream(f)) {
            return readAll(in, max);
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

    static String sha256(byte[] data) {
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

package app.stark.rokid;

import android.os.Build;
import android.util.Log;

import java.io.IOException;

import app.stark.rokid.core.StudioLink;

/**
 * Пакеты из Studio по Wi‑Fi (spec/stark-link-v1.md). Пока приложение на экране, поток раз в 3 с
 * спрашивает Studio о текущем пакете; новый (другой sha256) скачивается, проверяется и кладётся
 * в inbox/ вместе с сигналом current.json — дальше его открывает тот же путь, что и пакет по кабелю.
 * При ошибках сети пауза растёт до 30 с.
 */
final class WifiLink {
    static final String TAG = "StarkWifi";
    static final long POLL_MS = 3000, MAX_BACKOFF_MS = 30000;

    /** Состояние для интерфейса (вызывается из потока опроса). */
    interface Listener {
        /** text — короткая строка состояния; changed — состояние сменилось (стоит показать баннер). */
        void onWifiState(String text, boolean ok, boolean changed);

        /** sha256 открытого сейчас пакета (чтобы не скачивать его же). */
        String loadedSha();
    }

    private final PackageStore store;
    private final Listener listener;
    private final Object lock = new Object();
    private Thread thread;
    private volatile boolean running;
    private volatile int gen;          // поток прошлого onResume, не успевший выйти, видит чужое поколение
    private boolean wake;
    private StudioLink.Client client;
    private String delivered, lastState;

    WifiLink(PackageStore store, Listener listener) {
        this.store = store;
        this.listener = listener;
    }

    void start() {
        synchronized (lock) {
            if (running) return;
            running = true;
            wake = true;
            final int g = ++gen;
            thread = new Thread(() -> loop(g), "stark-wifi");
            thread.setDaemon(true);
            thread.start();
        }
    }

    void stop() {
        synchronized (lock) {
            running = false;
            lock.notifyAll();
        }
    }

    /** Спросить Studio сейчас же (после сопряжения или возврата в приложение). */
    void wake() {
        synchronized (lock) {
            wake = true;
            lock.notifyAll();
        }
    }

    private boolean alive(int g) {
        return running && gen == g;
    }

    private void loop(int g) {
        long backoff = POLL_MS;
        while (alive(g)) {
            StudioLink.Pairing p = store.pairing();
            if (p == null) {
                client = null;
                lastState = null;
                sleep(g, Long.MAX_VALUE);
                continue;
            }
            if (client == null || !client.pairing.equals(p)) {
                client = new StudioLink.Client(p, "Rokid " + Build.MODEL);
                lastState = null;
            }
            try {
                poll();
                backoff = POLL_MS;
            } catch (StudioLink.FatalException e) {
                state(e.getMessage(), false);
                backoff = MAX_BACKOFF_MS;
            } catch (IOException | RuntimeException e) {
                Log.i(TAG, "Studio недоступна: " + e);
                state("Wi‑Fi: нет связи со Studio " + p.host(), false);
                backoff = Math.min(MAX_BACKOFF_MS, backoff * 2);
            }
            sleep(g, backoff);
        }
    }

    private void poll() throws IOException {
        StudioLink.Current c = client.current();
        String host = hostOf(client.base());
        if (c.pkg == null) {
            state("Wi‑Fi: на связи со Studio " + host + " · пакет не отправлен", true);
            return;
        }
        state("Wi‑Fi: на связи со Studio " + host, true);
        String sha = c.pkg.sha256;
        if (sha.equals(delivered) || sha.equalsIgnoreCase(listener.loadedSha()) || sha.equalsIgnoreCase(store.handledSignal())) return;
        StudioLink.Download d = client.download();
        if (d.sha256.equalsIgnoreCase(listener.loadedSha()) || d.sha256.equalsIgnoreCase(store.handledSignal())) {
            delivered = d.sha256;          // пока скачивали, Studio вернула уже открытую версию
            return;
        }
        store.deliver(d.data, c.pkg.id, d.sha256, "wifi");
        delivered = d.sha256;
        Log.i(TAG, "пакет " + c.pkg.id + " v" + d.version + " (" + d.data.length + " байт) из " + client.base());
    }

    private void state(String text, boolean ok) {
        boolean changed = !text.equals(lastState);
        lastState = text;
        listener.onWifiState(text, ok, changed);
    }

    private static String hostOf(String base) {
        int s = base.indexOf("://");
        return s < 0 ? base : base.substring(s + 3);
    }

    private void sleep(int g, long ms) {
        synchronized (lock) {
            long until = ms == Long.MAX_VALUE ? Long.MAX_VALUE : System.currentTimeMillis() + ms;
            while (alive(g) && !wake) {
                long left = until - System.currentTimeMillis();
                if (left <= 0) break;
                try {
                    lock.wait(until == Long.MAX_VALUE ? 0 : left);
                } catch (InterruptedException e) {
                    return;
                }
            }
            wake = false;
        }
    }
}

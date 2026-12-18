package app.stark.rokid;

import android.Manifest;
import android.app.Activity;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.opengl.GLSurfaceView;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.text.SpannableStringBuilder;
import android.text.Spanned;
import android.text.style.ForegroundColorSpan;
import android.util.DisplayMetrics;
import android.util.Log;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.Surface;
import android.view.View;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import app.stark.rokid.core.StarkPackage;
import app.stark.rokid.core.StepText;
import app.stark.rokid.core.StudioLink;
import app.stark.rokid.core.TouchGesture;

/**
 * Stark для Rokid Glasses: пошаговая сборка по пакету .stark из Stark Studio.
 *
 * Управление тачпадом на дужке: свайп вперёд/назад = следующий/предыдущий шаг (один свайп = один шаг),
 * касание = пункты проверки и повтор анимации, двойное касание = меню (долгое касание прошивка Rokid отдаёт
 * голосовому ассистенту, а двойное присылает клавишей «назад»); выход — пунктом меню.
 * Пакеты приходят по USB-кабелю (см. {@link PackageStore}) или по Wi‑Fi из Studio ({@link WifiLink}):
 * пункт меню «Wi‑Fi: подключить к Studio» включает камеру, и очки читают QR-код с экрана Studio.
 *
 * Два режима 3D-схемы (меню «Модель»): «на листе» — модель в натуральную величину стоит на листе A4
 * с QR-меткой, камера очков следит за листом ({@link ArTracker}), и модель можно обойти со всех сторон;
 * «перед глазами» — как в 0.2.2, сборка висит перед глазами и слегка покачивается.
 */
public class MainActivity extends Activity {
    static final String TAG = "Stark";
    static final int WHITE = Color.WHITE, CYAN = 0xFF22C8F5, ORANGE = 0xFFFF8C1F, YELLOW = 0xFFFFD54A, GRAY = 0xFF9AA3B2;
    static final long POLL_MS = 800, LONG_PRESS_MS = 650, DOUBLE_TAP_MS = 400;
    static final long NAV_COOLDOWN_MS = 250, NAV_COOLDOWN_LOW_MS = 600;

    static final int REQ_CAMERA = 11;
    static final long AR_TICK_MS = 250;
    static final float FOV_DEFAULT = 26f;                   // поле зрения дисплея Rokid по диагонали (23–30° по разным данным)
    static final float[] SCALES = {1f, 0.5f, 2f};
    static final String[] SCALE_NAMES = {"1:1", "1:2", "2:1"};

    enum Mode { WAITING, LOADING, STEP, DONE, MENU, CALIB, PAIR }
    enum Action { NEXT, PREV, OK, MENU, BACK }

    private PackageStore store;
    private ModelRenderer renderer;
    private GLSurfaceView glView;
    private LinearLayout hud;
    private TextView header, hint, details, review, checks, overlay, banner, arHint;
    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final TouchGesture touch = new TouchGesture();

    private StarkPackage pkg;
    private PackageStore.Source source;
    private Mode mode = Mode.WAITING, beforeMenu = Mode.WAITING, beforeCalib = Mode.STEP;
    private int step, menuIndex, screenW, screenH;
    private boolean showChecks, reversed, show3d, lowSensitivity;
    private String lang, requestSha, lastError;
    private long okDownAt, lastNavAt, animStart;
    private boolean okLongFired, resumed;
    private long lastTapUpAt, menuOpenedAt;
    static final long MENU_GUARD_MS = 600;
    /** Одиночное касание срабатывает с задержкой: вдруг это первое касание двойного (= меню). */
    private final Runnable singleTap = () -> act(Action.OK);
    private int keySwipeFwd, keySwipeBack, keyDoubleTap;
    private final List<Runnable> menuActions = new ArrayList<>();

    // режим «на листе»
    private ArTracker tracker;
    private boolean anchored, onQr, gyro, cameraDenied, askingCamera;
    private float fovDiag, offX, offY;
    private int scaleIndex;
    private final Runnable arTick = new Runnable() {
        @Override
        public void run() {
            tracker.checkStalled();
            updateArHint();
            if (resumed) ui.postDelayed(this, AR_TICK_MS);
        }
    };

    private final Runnable poll = new Runnable() {
        @Override
        public void run() {
            StudioLink.Pairing link = store.pollLinkFile();
            if (link != null) paired(link, "по кабелю");
            PackageStore.Source s = store.pollSignal();
            if (s != null && (pkg == null || s.sha256 == null || !s.sha256.equalsIgnoreCase(pkg.sha256))) load(s, true);
            if (resumed) ui.postDelayed(this, POLL_MS);
        }
    };
    private final Runnable hideBanner = () -> banner.setVisibility(View.GONE);

    // Wi‑Fi: пакеты из Studio без кабеля
    static final long PAIR_TIMEOUT_MS = 90_000;
    private WifiLink wifi;
    private volatile String loadedSha;
    private String wifiText;
    private Mode beforePair = Mode.WAITING;
    private long lastNotStudioAt;
    private final Runnable pairTimeout = () -> {
        if (mode != Mode.PAIR) return;
        endPair();
        say("QR-код Studio не найден. Или отправьте один раз по кабелю: очки подключатся сами");
    };

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        store = new PackageStore(this);
        reversed = store.flag("reversed", false);
        lowSensitivity = store.flag("lowSensitivity", false);
        show3d = store.flag("show3d", true);
        anchored = store.flag("anchored", true);
        // по умолчанию на QR: дисплей Rokid ~26° по диагонали, крест на 135 мм ближе уходит под нижний край
        onQr = store.flag("modelOnQr", true);
        gyro = store.flag("gyro", false);
        fovDiag = store.num("fovDiag", FOV_DEFAULT);
        offX = store.num("offX", 0);
        offY = store.num("offY", 0);
        scaleIndex = Math.max(0, Math.min(SCALES.length - 1, (int) store.num("scaleIndex", 0)));
        lang = store.lang();
        tracker = new ArTracker(this, displayRotation(), msg -> ui.post(() -> {
            say(msg);
            applyAr();
        }));
        // коды тачпада Rokid (YodaOS-Sprite): F13/F14/PROG3 в Generic.kl
        keySwipeFwd = KeyEvent.keyCodeFromString("KEYCODE_SPRITE_SWIPE_FORWARD");
        keySwipeBack = KeyEvent.keyCodeFromString("KEYCODE_SPRITE_SWIPE_BACK");
        keyDoubleTap = KeyEvent.keyCodeFromString("KEYCODE_SPRITE_DOUBLE_TAP");
        buildUi();
        wifi = new WifiLink(store, new WifiLink.Listener() {
            @Override
            public void onWifiState(String text, boolean ok, boolean changed) {
                ui.post(() -> {
                    wifiText = text;
                    if (changed && mode != Mode.MENU) say(text);
                    if (mode == Mode.WAITING) render();
                });
            }

            @Override
            public String loadedSha() {
                return loadedSha;
            }
        });

        PackageStore.Source fromStudio = store.pollSignal();
        PackageStore.Source last = store.last();
        // новый пакет из Studio, пришедший пока приложение было закрыто, важнее прошлого
        if (fromStudio != null && !fromStudio.sha256.equalsIgnoreCase(store.handledSignal())) load(fromStudio, true);
        else if (last != null) load(last, false);
        else if (fromStudio != null) load(fromStudio, true);
        else render();
    }

    // ---------- интерфейс ----------

    private void buildUi() {
        DisplayMetrics dm = getResources().getDisplayMetrics();
        screenW = dm.widthPixels;
        screenH = dm.heightPixels;
        float base = Math.min(screenW, screenH);
        int pad = Math.round(base * 0.04f);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.BLACK);

        renderer = new ModelRenderer();
        glView = new GLSurfaceView(this);
        glView.setEGLContextClientVersion(2);
        glView.setEGLConfigChooser(8, 8, 8, 8, 16, 0);
        glView.setPreserveEGLContextOnPause(true);
        glView.setRenderer(renderer);
        root.addView(glView, new FrameLayout.LayoutParams(-1, -1));

        hud = new LinearLayout(this);
        hud.setOrientation(LinearLayout.VERTICAL);
        hud.setPadding(pad, pad / 2, pad, pad);
        header = text(base * 0.046f, CYAN, false);
        hint = text(base * 0.070f, WHITE, true);
        details = text(base * 0.050f, ORANGE, false);
        review = text(base * 0.046f, YELLOW, false);
        checks = text(base * 0.048f, WHITE, false);
        for (TextView t : new TextView[] {header, hint, details, review, checks}) hud.addView(t);
        root.addView(hud, new FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM));
        hud.addOnLayoutChangeListener((v, l, t, r, b, ol, ot, or, ob) -> renderer.setInsets(0, show3d ? b - t : 0));

        overlay = text(base * 0.062f, WHITE, false);
        overlay.setGravity(Gravity.CENTER);
        overlay.setPadding(pad, pad, pad, pad);
        root.addView(overlay, new FrameLayout.LayoutParams(-1, -1));

        banner = text(base * 0.046f, WHITE, false);
        banner.setGravity(Gravity.CENTER);
        banner.setBackgroundColor(0xCC0B2530);
        banner.setPadding(pad, pad / 3, pad, pad / 3);
        banner.setVisibility(View.GONE);
        root.addView(banner, new FrameLayout.LayoutParams(-1, -2, Gravity.TOP));

        arHint = text(base * 0.046f, YELLOW, false);
        arHint.setGravity(Gravity.CENTER);
        arHint.setPadding(pad, pad / 3, pad, pad / 3);
        arHint.setVisibility(View.GONE);
        root.addView(arHint, new FrameLayout.LayoutParams(-1, -2, Gravity.TOP));

        setContentView(root);
    }

    private TextView text(float px, int color, boolean bold) {
        TextView t = new TextView(this);
        t.setTextSize(TypedValue.COMPLEX_UNIT_PX, px);
        t.setTextColor(color);
        t.setTypeface(Typeface.create("sans-serif-condensed", bold ? Typeface.BOLD : Typeface.NORMAL));
        t.setLineSpacing(0, 1.05f);
        return t;
    }

    private void say(String msg) {
        banner.setText(msg);
        banner.setVisibility(View.VISIBLE);
        ui.removeCallbacks(hideBanner);
        ui.postDelayed(hideBanner, 3500);
    }

    /** Перерисовать HUD и 3D-схему под текущий режим. */
    private void render() {
        boolean model3d = show3d && pkg != null && (mode == Mode.STEP || mode == Mode.DONE || mode == Mode.CALIB
                || (mode == Mode.MENU && beforeMenu != Mode.WAITING));
        glView.setVisibility(model3d ? View.VISIBLE : View.INVISIBLE);
        hud.setVisibility(mode == Mode.STEP || (mode == Mode.MENU && beforeMenu == Mode.STEP) ? View.VISIBLE : View.GONE);
        hud.setGravity(show3d ? Gravity.BOTTOM : Gravity.CENTER_VERTICAL);
        FrameLayout.LayoutParams lp = (FrameLayout.LayoutParams) hud.getLayoutParams();
        if (lp.height != (show3d ? -2 : -1)) {
            lp.height = show3d ? -2 : -1;
            hud.setLayoutParams(lp);
        }
        overlay.setBackgroundColor(mode == Mode.MENU || mode == Mode.PAIR ? 0xE6000000 : Color.TRANSPARENT);
        overlay.setVisibility(mode == Mode.STEP ? View.GONE : View.VISIBLE);

        switch (mode) {
            case WAITING:
                overlay.setText(waitingText());
                break;
            case LOADING:
                overlay.setText("Загрузка…");
                break;
            case DONE:
                overlay.setGravity(Gravity.CENTER_HORIZONTAL | Gravity.BOTTOM);
                overlay.setText("Сборка завершена\n" + "Все " + StepText.steps(pkg.steps.size()) + " выполнены\n\nкасание — начать сначала");
                break;
            case MENU:
                overlay.setGravity(Gravity.CENTER);
                overlay.setText(menuText());
                break;
            case CALIB:
                overlay.setGravity(Gravity.CENTER_HORIZONTAL | Gravity.BOTTOM);
                overlay.setText(calibText());
                break;
            case PAIR:
                overlay.setGravity(Gravity.CENTER);
                overlay.setText(pairText());
                break;
            default:
                break;
        }
        if (mode == Mode.WAITING || mode == Mode.LOADING) overlay.setGravity(Gravity.CENTER);
        if (mode == Mode.STEP) {
            StarkPackage.Step st = pkg.steps.get(step);
            String name = pkg.productName == null || pkg.productName.isEmpty() ? "" : "  ·  " + pkg.productName;
            header.setText(StepText.header(step, pkg.steps.size()) + name + (source != null && source.isSample() ? "  ·  Образец" : ""));
            hint.setText(pkg.hint(st, lang));
            setOrHide(details, StepText.details(st));
            setOrHide(review, StepText.review(st));
            setOrHide(checks, showChecks ? StepText.checks(st) : "");
        }
        updateFrame();
        applyAr();
        updateArHint();
    }

    private static void setOrHide(TextView t, String s) {
        t.setText(s);
        t.setVisibility(s.isEmpty() ? View.GONE : View.VISIBLE);
    }

    private String waitingText() {
        String err = lastError != null ? "\n\n" + lastError : "";
        String w = wifiText != null ? wifiText : store.pairing() == null ? "по Wi‑Fi: меню → «Wi‑Fi: подключить к Studio»" : "Wi‑Fi: ищу Studio…";
        return "Stark\n\nНажмите «На очки» в Stark Studio\n(очки на кабеле или в той же Wi‑Fi сети)\n" + w
                + "\n\nдвойное касание — меню (образец)" + err;
    }

    private void updateFrame() {
        if (pkg == null) {
            renderer.setFrame(null);
            return;
        }
        Map<String, Integer> status = new HashMap<>();
        Map<String, float[][]> paths = new HashMap<>();
        boolean done = mode == Mode.DONE || (mode == Mode.MENU && beforeMenu == Mode.DONE);
        for (int i = 0; i < pkg.steps.size(); i++) {
            StarkPackage.Step st = pkg.steps.get(i);
            for (String id : st.parts) status.put(id, done ? ModelRenderer.FULL : i < step ? ModelRenderer.DONE : i == step ? ModelRenderer.CURRENT : ModelRenderer.HIDDEN);
            for (StarkPackage.Fastener f : st.fasteners)
                for (String id : f.partIds) status.put(id, done ? ModelRenderer.FULL : i < step ? ModelRenderer.DONE : i == step ? ModelRenderer.FASTENER : ModelRenderer.HIDDEN);
            if (i == step && !done) for (String id : StarkPackage.stepParts(st)) paths.put(id, StarkPackage.pathOf(st, id));
        }
        renderer.setFrame(new ModelRenderer.Frame(pkg.model, status, paths, animStart));
    }

    // ---------- загрузка пакетов ----------

    private void load(PackageStore.Source s, boolean fromStudio) {
        requestSha = s.sha256;
        if (pkg == null) {
            mode = Mode.LOADING;
            render();
        } else if (fromStudio) {
            say("Получаю пакет из Studio…");
        }
        io.execute(() -> {
            try {
                StarkPackage p = store.open(s);
                ui.post(() -> onLoaded(s, p, fromStudio));
            } catch (Exception e) {
                Log.w(TAG, "пакет не открылся", e);
                String msg = e.getMessage() != null ? e.getMessage() : e.toString();
                ui.post(() -> onLoadFailed(s, msg, fromStudio));
            }
        });
    }

    private void onLoaded(PackageStore.Source s, StarkPackage p, boolean fromStudio) {
        pkg = p;
        source = s;
        lastError = null;
        store.opened(s, p);
        if (fromStudio) store.setHandledSignal(s.sha256);
        if (!p.hintLanguages().contains(lang)) lang = p.hintLanguages().get(0);
        step = Math.min(store.step(p.sha256), p.steps.size() - 1);
        showChecks = false;
        animStart = System.currentTimeMillis();
        loadedSha = p.sha256;
        if (mode == Mode.PAIR) beforePair = Mode.STEP;
        else mode = Mode.STEP;
        render();
        writeStatus(null);
        if (fromStudio) say("Открыт: " + p.productName + " (" + StepText.steps(p.steps.size()) + ")");
    }

    private void onLoadFailed(PackageStore.Source s, String msg, boolean fromStudio) {
        if (fromStudio) store.setHandledSignal(s.sha256);
        lastError = (fromStudio ? "Пакет из Studio отклонён: " : "Пакет не открылся: ") + msg;
        writeStatus(lastError);
        if (pkg == null && mode != Mode.PAIR) {
            mode = Mode.WAITING;
            render();
        } else {
            say(lastError);
        }
    }

    private void writeStatus(String error) {
        StarkPackage p = pkg;
        int st = step;
        String sha = requestSha;
        int w = screenW, h = screenH;
        io.execute(() -> store.writeStatus(p, sha, st, error, w, h));
    }

    // ---------- шаги ----------

    private void goStep(int i) {
        step = i;
        showChecks = false;
        animStart = System.currentTimeMillis();
        mode = Mode.STEP;
        store.setStep(pkg.sha256, step);
        render();
        writeStatus(null);
    }

    private void act(Action a) {
        switch (mode) {
            case MENU:
                // одно двойное касание может прийти двумя клавишами: не закрывать только что открытое меню
                if ((a == Action.BACK || a == Action.MENU) && SystemClock.uptimeMillis() - menuOpenedAt < MENU_GUARD_MS) return;
                if (a == Action.NEXT) menuIndex = (menuIndex + 1) % menuActions.size();
                else if (a == Action.PREV) menuIndex = (menuIndex + menuActions.size() - 1) % menuActions.size();
                else if (a == Action.OK) {
                    Runnable r = menuActions.get(menuIndex);
                    mode = beforeMenu;
                    r.run();
                    if (mode == Mode.MENU) return;
                } else mode = beforeMenu;
                render();
                return;
            case STEP:
                if (a == Action.NEXT) {
                    if (step + 1 < pkg.steps.size()) goStep(step + 1);
                    else {
                        mode = Mode.DONE;
                        render();
                    }
                } else if (a == Action.PREV) {
                    if (step > 0) goStep(step - 1);
                    else say("Это первый шаг");
                } else if (a == Action.OK) {
                    showChecks = !showChecks && !pkg.steps.get(step).checks.isEmpty();
                    animStart = System.currentTimeMillis();
                    render();
                } else openMenu();                          // MENU и «назад» (двойное касание Rokid)
                return;
            case CALIB:
                if (a == Action.NEXT || a == Action.PREV) adjustCalib(a == Action.NEXT ? 1 : -1);
                else if (a == Action.OK) aimAtCross();
                else {
                    mode = beforeCalib;
                    say("Калибровка сохранена");
                }
                render();
                return;
            case DONE:
                if (a == Action.OK) goStep(0);
                else if (a == Action.PREV) goStep(pkg.steps.size() - 1);
                else if (a == Action.NEXT) say("Это последний шаг");
                else openMenu();
                return;
            case PAIR:
                if (a == Action.MENU || a == Action.OK || a == Action.BACK) {
                    endPair();
                    say("Подключение по Wi‑Fi отменено");
                }
                return;
            default:
                if (a == Action.MENU || a == Action.OK || a == Action.BACK) openMenu();
        }
    }

    // ---------- меню ----------

    private final List<String> menuLabels = new ArrayList<>();

    private void openMenu() {
        menuOpenedAt = SystemClock.uptimeMillis();
        beforeMenu = mode;
        mode = Mode.MENU;
        menuIndex = 0;
        menuLabels.clear();
        menuActions.clear();
        if (pkg != null) {
            item("Продолжить", () -> { });
            item("Начать сборку сначала", () -> goStep(0));
            List<String> langs = pkg.hintLanguages();
            if (langs.size() > 1) item("Подсказки: " + lang, () -> {
                lang = langs.get((langs.indexOf(lang) + 1) % langs.size());
                store.setLang(lang);
                render();
            });
        }
        item("Модель: " + (anchored ? "на листе (QR)" : "перед глазами"), () -> {
            anchored = !anchored;
            store.setFlag("anchored", anchored);
            cameraDenied = false;
            if (anchored) startAr();
            else tracker.stop();
            say(anchored ? "Положите лист с QR на стол и посмотрите на него" : "Модель перед глазами");
            render();
        });
        if (anchored) item("Настройки листа…", this::openArMenu);
        item("Свайп: " + (reversed ? "обратный" : "обычный"), () -> {
            reversed = !reversed;
            store.setFlag("reversed", reversed);
            say(reversed ? "Свайп назад = следующий шаг" : "Свайп вперёд = следующий шаг");
        });
        item("Чувствительность свайпа: " + (lowSensitivity ? "низкая" : "обычная"), () -> {
            lowSensitivity = !lowSensitivity;
            store.setFlag("lowSensitivity", lowSensitivity);
            say(lowSensitivity ? "Один шаг за свайп, пауза 0,6 с" : "Один шаг за свайп, пауза 0,25 с");
        });
        item("3D-схема: " + (show3d ? "вкл" : "выкл"), () -> {
            show3d = !show3d;
            store.setFlag("show3d", show3d);
            render();
        });
        boolean linked = store.pairing() != null;
        item(linked ? "Wi‑Fi: подключить заново (QR)" : "Wi‑Fi: подключить к Studio", this::startPair);
        if (linked) item("Wi‑Fi: отключить", () -> {
            store.setPairing(null);
            wifiText = null;
            wifi.wake();
            say("Wi‑Fi отключён: пакеты только по кабелю");
            render();
        });
        if (source == null || !source.isSample()) item("Открыть образец", () -> load(new PackageStore.Source(null, null), false));
        item("Выход", this::finish);
        render();
    }

    /** Подменю режима «на листе»: калибровка, место и масштаб модели, гироскоп. */
    private void openArMenu() {
        menuOpenedAt = SystemClock.uptimeMillis();
        beforeMenu = mode;
        mode = Mode.MENU;
        menuIndex = 0;
        menuLabels.clear();
        menuActions.clear();
        item("Калибровка по листу", () -> {
            if (!tracker.isRunning()) {
                say("Камера не работает: калибровка недоступна");
                return;
            }
            beforeCalib = mode;
            mode = Mode.CALIB;
        });
        item("Место модели: " + (onQr ? "на QR-коде" : "у креста"), () -> {
            onQr = !onQr;
            store.setFlag("modelOnQr", onQr);
        });
        item("Масштаб: " + SCALE_NAMES[scaleIndex], () -> {
            scaleIndex = (scaleIndex + 1) % SCALES.length;
            store.setNum("scaleIndex", scaleIndex);
        });
        item("Гироскоп: " + (gyro ? "вкл" : "выкл"), () -> {
            gyro = !gyro;
            store.setFlag("gyro", gyro);
            tracker.setGyro(gyro);
            say(gyro ? "Модель держится на месте и между кадрами камеры" : "Только камера");
        });
        item("Сбросить калибровку", () -> {
            fovDiag = FOV_DEFAULT;
            offX = offY = 0;
            saveCalib();
            say("Калибровка сброшена");
        });
        item("Назад", this::openMenu);
        render();
    }

    private void item(String label, Runnable r) {
        menuLabels.add(label);
        menuActions.add(r);
    }

    private CharSequence menuText() {
        SpannableStringBuilder b = new SpannableStringBuilder();
        for (int i = 0; i < menuLabels.size(); i++) {
            int start = b.length();
            b.append(i == menuIndex ? "›  " : "    ").append(menuLabels.get(i)).append("    \n");
            if (i == menuIndex) b.setSpan(new ForegroundColorSpan(CYAN), start, b.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        }
        int start = b.length();
        b.append("\nсвайп — выбор · касание — ОК · назад — закрыть");
        b.setSpan(new ForegroundColorSpan(GRAY), start, b.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        return b;
    }

    // ---------- Wi‑Fi: подключение к Studio по QR ----------

    /** Включить камеру и ждать QR-код Studio (окно «Wi‑Fi» в редакторе). */
    private void startPair() {
        beforePair = mode;
        mode = Mode.PAIR;
        cameraDenied = false;
        tracker.qrListener = text -> ui.post(() -> onPairQr(text));
        startAr();
        ui.removeCallbacks(pairTimeout);
        ui.postDelayed(pairTimeout, PAIR_TIMEOUT_MS);
        render();
    }

    private void onPairQr(String text) {
        if (mode != Mode.PAIR) return;
        StudioLink.Pairing p = StudioLink.parse(text);
        if (p != null) {
            endPair();
            paired(p, "по QR-коду");
        } else if (SystemClock.uptimeMillis() - lastNotStudioAt > 3000) {
            lastNotStudioAt = SystemClock.uptimeMillis();
            say("Это не QR-код Stark Studio: откройте в редакторе окно «Wi‑Fi»");
        }
    }

    private void endPair() {
        tracker.qrListener = null;
        ui.removeCallbacks(pairTimeout);
        if (mode == Mode.PAIR) mode = beforePair;
        if (!anchored) tracker.stop();
        render();
    }

    private void paired(StudioLink.Pairing p, String how) {
        boolean same = p.equals(store.pairing());
        store.setPairing(p);
        wifiText = null;
        wifi.wake();
        if (!same) say("Wi‑Fi: подключено к Studio " + p.host() + " " + how);
        if (mode == Mode.WAITING) render();
    }

    private CharSequence pairText() {
        SpannableStringBuilder b = new SpannableStringBuilder("Wi‑Fi: подключение к Studio\n\n");
        int start = b.length();
        b.append("В Stark Studio нажмите «Wi‑Fi» и посмотрите\nна QR-код на экране с 30–50 см\n\n");
        b.setSpan(new ForegroundColorSpan(CYAN), start, b.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        b.append(tracker.isRunning() ? "Камера включена…" : cameraDenied ? "Нет доступа к камере" : "Включаю камеру…");
        start = b.length();
        b.append("\n\nочки и компьютер — в одной Wi‑Fi сети\nкасание — отмена");
        b.setSpan(new ForegroundColorSpan(GRAY), start, b.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        return b;
    }

    // ---------- режим «на листе» ----------

    private int displayRotation() {
        switch (getWindowManager().getDefaultDisplay().getRotation()) {
            case Surface.ROTATION_90: return 90;
            case Surface.ROTATION_180: return 180;
            case Surface.ROTATION_270: return 270;
            default: return 0;
        }
    }

    /** Включить камеру для режима «на листе»; разрешение спрашивается один раз (диалог на очках). */
    private void startAr() {
        if (!(anchored || mode == Mode.PAIR) || !resumed || tracker.isRunning()) return;
        if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
            tracker.start(gyro);
            applyAr();
        } else if (!cameraDenied && !askingCamera) {
            askingCamera = true;
            requestPermissions(new String[] {Manifest.permission.CAMERA}, REQ_CAMERA);
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] results) {
        if (requestCode != REQ_CAMERA) return;
        askingCamera = false;
        if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) {
            startAr();
        } else {
            cameraDenied = true;
            if (mode == Mode.PAIR) {
                endPair();
                say("Нет доступа к камере: подключите Wi‑Fi, отправив пакет один раз по кабелю");
            } else say("Нет доступа к камере: модель перед глазами");
        }
        render();
    }

    /** Передать рендереру режим: на листе (камера работает) или перед глазами. */
    private void applyAr() {
        if (anchored && tracker.isRunning())
            renderer.setAr(new ModelRenderer.Ar(tracker, fovDiag, offX, offY, SCALES[scaleIndex], onQr, mode == Mode.CALIB));
        else renderer.setAr(null);
    }

    private void updateArHint() {
        boolean model3d = glView.getVisibility() == View.VISIBLE;
        String msg = "";
        if (model3d && anchored) {
            if (!tracker.isRunning()) msg = cameraDenied ? "Нет доступа к камере · модель перед глазами" : "";
            else if (tracker.cameraIdle()) msg = "Камера занята системой — переподключаюсь…";
            else if (tracker.secondsSinceSeen() > 1f) msg = "Посмотрите на лист с QR-кодом";
            else msg = offscreenHint(renderer.anchorNdc);
            tracker.anchorNdc = renderer.anchorNdc;
        }
        arHint.setText(msg);
        arHint.setVisibility(msg.isEmpty() || banner.getVisibility() == View.VISIBLE ? View.GONE : View.VISIBLE);
    }

    /** Лист виден, а модель вне дисплея: подсказать, куда повернуть голову. */
    private static String offscreenHint(float[] a) {
        if (a == null) return "";
        if (a[2] <= 0) return "Модель позади — повернитесь к листу";
        String h = a[0] < -1.05f ? "левее ←" : a[0] > 1.05f ? "правее →" : "";
        String v = a[1] < -1.05f ? "ниже ↓" : a[1] > 1.05f ? "выше ↑" : "";
        if (h.isEmpty() && v.isEmpty()) return "";
        return "Модель " + (h.isEmpty() ? v : v.isEmpty() ? h : v + ", " + h);
    }

    /** Свайп при калибровке: размер (поле зрения дисплея) — подогнать зелёную рамку к краям листа. */
    private void adjustCalib(int dir) {
        fovDiag = Math.max(10f, Math.min(60f, fovDiag + 0.5f * dir));
        saveCalib();
    }

    /**
     * Калибровка в одно касание: человек навёл прицел в центре дисплея на настоящий крест листа —
     * сдвигаем проекцию так, чтобы и нарисованный крест оказался в центре. Убирает разницу
     * направлений камеры очков и глаза (камера стоит в другом месте оправы и наклонена).
     */
    private void aimAtCross() {
        float[] c = renderer.crossNdc;
        if (c == null || c[2] <= 0 || tracker.secondsSinceSeen() > 0.5f) {
            say("Лист не виден — посмотрите на него");
            return;
        }
        offX -= c[0] * glView.getWidth() / 2f;
        offY -= c[1] * glView.getHeight() / 2f;
        saveCalib();
        say("Крест совмещён. Свайпом подгоните размер рамки");
    }

    private void saveCalib() {
        store.setNum("fovDiag", fovDiag);
        store.setNum("offX", offX);
        store.setNum("offY", offY);
        applyAr();
    }

    private CharSequence calibText() {
        SpannableStringBuilder b = new SpannableStringBuilder("1. Наведите жёлтый «+» на крест листа и коснитесь\n"
                + "2. Свайпом подгоните зелёную рамку к краям листа\n");
        int start = b.length();
        b.append(String.format(java.util.Locale.ROOT, "сдвиг %d, %d px · размер %.1f°\n", Math.round(offX), Math.round(offY), fovDiag));
        b.setSpan(new ForegroundColorSpan(CYAN), start, b.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        start = b.length();
        b.append("двойное касание — готово");
        b.setSpan(new ForegroundColorSpan(GRAY), start, b.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
        return b;
    }

    // ---------- ввод ----------

    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        int code = e.getKeyCode();
        boolean down = e.getAction() == KeyEvent.ACTION_DOWN, first = down && e.getRepeatCount() == 0;
        if (isOk(code)) {           // касание: одно = ОК, двойное (или долгое, где его не забирает система) = меню
            if (first) {
                okDownAt = e.getEventTime();
                okLongFired = false;
            } else if (down && !okLongFired && e.getEventTime() - okDownAt >= LONG_PRESS_MS) {
                okLongFired = true;
                act(Action.MENU);
            } else if (!down && !okLongFired) {
                long t = e.getEventTime();
                if (mode == Mode.MENU || mode == Mode.CALIB) {
                    act(Action.OK);             // в меню и калибровке без задержки
                } else if (t - lastTapUpAt < DOUBLE_TAP_MS) {
                    ui.removeCallbacks(singleTap);
                    lastTapUpAt = 0;
                    act(Action.MENU);
                } else {
                    lastTapUpAt = t;
                    ui.postDelayed(singleTap, DOUBLE_TAP_MS);
                }
            }
            return true;
        }
        Action a = null;
        boolean swipe = false;
        if (code == keySwipeFwd && code != KeyEvent.KEYCODE_UNKNOWN || code == KeyEvent.KEYCODE_DPAD_RIGHT || code == KeyEvent.KEYCODE_DPAD_DOWN) {
            a = Action.NEXT;
            swipe = true;
        } else if (code == keySwipeBack && code != KeyEvent.KEYCODE_UNKNOWN || code == KeyEvent.KEYCODE_DPAD_LEFT || code == KeyEvent.KEYCODE_DPAD_UP) {
            a = Action.PREV;
            swipe = true;
        } else if (code == KeyEvent.KEYCODE_PAGE_DOWN || code == KeyEvent.KEYCODE_MEDIA_NEXT) a = Action.NEXT;
        else if (code == KeyEvent.KEYCODE_PAGE_UP || code == KeyEvent.KEYCODE_MEDIA_PREVIOUS) a = Action.PREV;
        else if (code == KeyEvent.KEYCODE_MENU || (code == keyDoubleTap && code != KeyEvent.KEYCODE_UNKNOWN)) a = Action.MENU;
        else if (code == KeyEvent.KEYCODE_BACK || code == KeyEvent.KEYCODE_ESCAPE) {
            if (!down && !insideSwipe(e.getEventTime())) act(Action.BACK);   // по отпусканию, как в системе
            return true;
        } else if (code == KeyEvent.KEYCODE_NOTIFICATION) {
            return true;                    // тачпад Rokid шлёт его (KEY_DASHBOARD) в начале каждого касания
        }
        if (a == null) {
            if (first) Log.i(TAG, "клавиша без действия: " + KeyEvent.keyCodeToString(code));
            return super.dispatchKeyEvent(e);
        }
        if (first) {
            Log.d(TAG, "клавиша " + KeyEvent.keyCodeToString(code) + " t=" + e.getEventTime());
            if ((a == Action.NEXT || a == Action.PREV) && insideSwipe(e.getEventTime())) return true;
            if (swipe && reversed && mode != Mode.MENU) a = a == Action.NEXT ? Action.PREV : Action.NEXT;
            act(a);
        }
        return true;
    }

    /**
     * Тачпад Rokid на один свайп шлёт пару клавиш (RIGHT+DOWN вперёд, LEFT+UP назад, иногда BACK):
     * всё, что пришло в течение паузы после предыдущего события, считается тем же свайпом.
     */
    private boolean insideSwipe(long t) {
        boolean same = t - lastNavAt < navCooldownMs();
        lastNavAt = t;              // пока идут события, пауза отсчитывается заново
        return same;
    }

    /** Пауза между переключениями шагов: обычная чувствительность или низкая (для «дрожащего» тачпада). */
    private long navCooldownMs() {
        return lowSensitivity ? NAV_COOLDOWN_LOW_MS : NAV_COOLDOWN_MS;
    }

    private static boolean isOk(int code) {
        return code == KeyEvent.KEYCODE_ENTER || code == KeyEvent.KEYCODE_DPAD_CENTER
                || code == KeyEvent.KEYCODE_NUMPAD_ENTER || code == KeyEvent.KEYCODE_SPACE;
    }

    @Override
    public boolean dispatchTouchEvent(MotionEvent e) {     // экран телефона / Rokid Station / эмулятор
        if (e.getActionMasked() == MotionEvent.ACTION_DOWN) touch.down(e.getX(), e.getY(), e.getEventTime());
        else if (e.getActionMasked() == MotionEvent.ACTION_UP) {
            TouchGesture.Action g = touch.up(e.getX(), e.getY(), e.getEventTime(), Math.min(screenW, screenH) * 0.12f);
            if (g == TouchGesture.Action.NEXT) act(Action.NEXT);
            else if (g == TouchGesture.Action.PREV) act(Action.PREV);
            else if (g == TouchGesture.Action.TAP) act(Action.OK);
            else if (g == TouchGesture.Action.LONG) act(Action.MENU);
        }
        return true;
    }

    // ---------- жизненный цикл ----------

    @Override
    protected void onResume() {
        super.onResume();
        resumed = true;
        glView.onResume();
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_FULLSCREEN
                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_STABLE);
        ui.removeCallbacks(poll);
        ui.postDelayed(poll, POLL_MS);
        ui.removeCallbacks(arTick);
        ui.post(arTick);
        startAr();
        applyAr();
        wifi.start();
    }

    @Override
    protected void onPause() {
        resumed = false;
        wifi.stop();
        if (mode == Mode.PAIR && !askingCamera) endPair();
        ui.removeCallbacks(poll);
        ui.removeCallbacks(arTick);
        if (!askingCamera) tracker.stop();      // диалог разрешения тоже ставит паузу
        renderer.setAr(null);
        glView.onPause();
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        io.shutdown();
        super.onDestroy();
    }
}

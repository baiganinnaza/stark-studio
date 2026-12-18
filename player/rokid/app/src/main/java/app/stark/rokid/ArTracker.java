package app.stark.rokid;

import android.content.Context;
import android.graphics.ImageFormat;
import android.graphics.Rect;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.media.Image;
import android.media.ImageReader;
import android.os.Build;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.SystemClock;
import android.util.Log;
import android.util.Size;
import android.util.SizeF;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.concurrent.atomic.AtomicBoolean;

import app.stark.rokid.core.Marker;
import app.stark.rokid.core.Mat4;
import app.stark.rokid.core.MarkerPose;

/**
 * Привязка модели к листу: камера очков ищет QR-метку Stark, по четырём точкам кода считается поза
 * листа относительно глаза. Превью нет (экран прозрачный), кадры YUV идут прямо в zxing.
 *
 * Гироскоп (по желанию): между кадрами камеры и пока метка не видна, поворот головы компенсируется
 * датчиком ориентации, так что модель стоит на месте, а не «плывёт» за взглядом.
 * Отладка: параметры камеры и счётчики пишутся в files/ar.json (читается по adb).
 */
final class ArTracker implements SensorEventListener, ModelRenderer.PoseSource {
    static final String TAG = "StarkAr";
    static final long LOST_NS = 1_000_000_000L, LOST_GYRO_NS = 6_000_000_000L;
    static final double MAX_ERROR = 0.012;          // средняя ошибка перепроекции (~10 px)

    interface Listener {
        void onTrackerError(String message);
    }

    /** Текст QR-кода, который не метка листа (QR подключения к Studio). Вызывается в потоке камеры. */
    interface QrListener {
        void onQr(String text);
    }

    /** Пока не null, каждый прочитанный «чужой» QR отдаётся сюда (режим подключения к Wi‑Fi). */
    volatile QrListener qrListener;

    private final Context ctx;
    private final Listener listener;
    private final File debugFile;
    private final int displayRotation;
    private HandlerThread thread;
    private Handler cam;
    private CameraDevice device;
    private CameraCaptureSession session;
    private ImageReader reader;
    private MarkerPose.Camera camModel;
    private boolean realtimeTs;
    private final AtomicBoolean busy = new AtomicBoolean();
    private volatile boolean running;
    private volatile long lastFrameMs;
    private int generation, reopens;
    volatile float[] anchorNdc;             // от рендерера, только для ar.json
    private byte[] luma, scratch;
    private Marker.Detection lastDet;           // для слежения (ректификация по прошлым точкам)
    private long lastDetNs;
    private boolean transposeNext;
    private int trackedCount;
    private final JSONObject info = new JSONObject();
    private int frames, detections, accepted;
    private long lastDebugMs;

    // поза: без гироскопа в системе глаза, с гироскопом в «мире» датчика
    private final MarkerPose.Filter filter = new MarkerPose.Filter();
    private volatile float[] pose;          // глаз ← метка (без гироскопа) или мир ← метка (с ним)
    private volatile boolean poseInWorld;
    private volatile Marker marker;
    private volatile long seenNs;

    // гироскоп: кольцевой буфер «устройство ← мир»
    private SensorManager sensors;
    private volatile boolean gyro;
    private final long[] rotTs = new long[64];
    private final float[][] rotM = new float[64][];
    private int rotHead;
    private volatile float[] rotNow;

    ArTracker(Context ctx, int displayRotationDeg, Listener listener) {
        this.ctx = ctx.getApplicationContext();
        this.displayRotation = displayRotationDeg;
        this.listener = listener;
        File dir = ctx.getExternalFilesDir(null);
        this.debugFile = dir != null ? new File(dir, "ar.json") : null;
    }

    boolean isRunning() {
        return running;
    }

    // ---------- то, что берёт рендерер ----------

    /** Матрица «глаз (OpenGL) ← метка» в метрах на текущий момент или null, если лист не виден. */
    @Override
    public float[] eyeFromMarker() {
        float[] p = pose;
        if (p == null) return null;
        long age = SystemClock.elapsedRealtimeNanos() - seenNs;
        if (!poseInWorld) return age < LOST_NS ? p : null;
        float[] r = rotNow;
        if (r == null || age > LOST_GYRO_NS) return null;
        return Mat4.mul(eyeFromWorld(r), p);
    }

    @Override
    public Marker marker() {
        return marker;
    }

    /** Секунд с последнего распознавания листа (большое число, если не было). */
    float secondsSinceSeen() {
        return pose == null ? 1e6f : (SystemClock.elapsedRealtimeNanos() - seenNs) / 1e9f;
    }

    // ---------- камера ----------

    void start(boolean useGyro) {
        if (running) {
            setGyro(useGyro);
            return;
        }
        running = true;
        filter.reset();
        pose = null;
        lastDet = null;
        thread = new HandlerThread("stark-ar");
        thread.start();
        cam = new Handler(thread.getLooper());
        setGyro(useGyro);
        lastFrameMs = SystemClock.uptimeMillis();
        cam.post(this::open);
    }

    /**
     * Открыть камеру (поток камеры). Камеру может забрать система (голосовой ассистент Rokid умеет
     * «смотреть»): тогда приходит onDisconnected/onError, и мы переоткрываем её, пока режим включён.
     */
    @SuppressWarnings("MissingPermission")      // разрешение проверяет MainActivity
    private void open() {
        if (!running || device != null) return;
        final int gen = ++generation;
        lastFrameMs = SystemClock.uptimeMillis();
        CameraManager cm = (CameraManager) ctx.getSystemService(Context.CAMERA_SERVICE);
        try {
            String id = pickCamera(cm);
            if (id == null) {
                fail("У очков не найдена камера");
                return;
            }
            CameraCharacteristics c = cm.getCameraCharacteristics(id);
            Size size = pickSize(c);
            boolean distOff = setupModel(c, size);
            info.put("camera", id).put("size", size.getWidth() + "x" + size.getHeight());
            reader = ImageReader.newInstance(size.getWidth(), size.getHeight(), ImageFormat.YUV_420_888, 2);
            reader.setOnImageAvailableListener(this::onImage, cam);
            cm.openCamera(id, new CameraDevice.StateCallback() {
                @Override
                public void onOpened(CameraDevice d) {
                    if (!running || gen != generation) {
                        d.close();
                        return;
                    }
                    device = d;
                    startSession(d, distOff, gen);
                }

                @Override
                public void onDisconnected(CameraDevice d) {
                    d.close();
                    if (gen == generation) retry("камеру забрало другое приложение");
                }

                @Override
                public void onError(CameraDevice d, int error) {
                    d.close();
                    if (gen == generation) retry("ошибка камеры " + error);
                }
            }, cam);
        } catch (SecurityException e) {
            fail("Нет доступа к камере");
        } catch (Exception e) {
            Log.e(TAG, "camera", e);
            retry("камера недоступна: " + e.getMessage());
        }
    }

    /** Закрыть камеру и открыть заново через 1,5 с (поток камеры). */
    private void retry(String why) {
        Log.w(TAG, "переподключение: " + why);
        closeCamera();
        reopens++;
        try {
            info.put("reopens", reopens).put("lastReopen", why);
        } catch (Exception ignored) {
        }
        writeDebug();
        if (running && cam != null) cam.postDelayed(this::open, 1500);
    }

    /** Кадров нет дольше 2 с: камеру держит кто-то другой или она переподключается. */
    boolean cameraIdle() {
        return running && SystemClock.uptimeMillis() - lastFrameMs > 2000;
    }

    /** Сторож (зовёт MainActivity): камера «открыта», но кадров нет 4 с — перезапустить. */
    void checkStalled() {
        Handler h = cam;
        if (running && h != null && SystemClock.uptimeMillis() - lastFrameMs > 4000) {
            lastFrameMs = SystemClock.uptimeMillis();
            h.post(() -> retry("нет кадров 4 с"));
        }
    }

    private void closeCamera() {
        generation++;
        try {
            if (session != null) session.close();
        } catch (RuntimeException ignored) {
        }
        session = null;
        if (device != null) device.close();
        device = null;
        if (reader != null) reader.close();
        reader = null;
    }

    @SuppressWarnings("deprecation")            // createCaptureSession(List) совместим с API 26
    private void startSession(CameraDevice d, boolean distOff, int gen) {
        try {
            d.createCaptureSession(Collections.singletonList(reader.getSurface()), new CameraCaptureSession.StateCallback() {
                @Override
                public void onConfigured(CameraCaptureSession s) {
                    if (gen != generation) {
                        s.close();
                        return;
                    }
                    session = s;
                    try {
                        CaptureRequest.Builder b = d.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW);
                        b.addTarget(reader.getSurface());
                        b.set(CaptureRequest.CONTROL_AF_MODE, CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE);
                        if (distOff && Build.VERSION.SDK_INT >= 28)
                            b.set(CaptureRequest.DISTORTION_CORRECTION_MODE, CaptureRequest.DISTORTION_CORRECTION_MODE_OFF);
                        s.setRepeatingRequest(b.build(), null, cam);
                    } catch (CameraAccessException | IllegalStateException e) {
                        retry("камера занята: " + e.getMessage());
                    }
                }

                @Override
                public void onConfigureFailed(CameraCaptureSession s) {
                    if (gen == generation) retry("сессия камеры не настроилась");
                }
            }, cam);
        } catch (CameraAccessException | IllegalStateException e) {
            retry("камера занята: " + e.getMessage());
        }
    }

    /**
     * Внутренние параметры для выбранного размера кадра. Порядок: калибровка производителя
     * (LENS_INTRINSIC_CALIBRATION + LENS_DISTORTION), иначе фокус и размер сенсора, иначе 109° по диагонали.
     * Возвращает true, если надо выключить программную коррекцию дисторсии (её делаем сами).
     */
    private boolean setupModel(CameraCharacteristics c, Size size) throws Exception {
        Integer so = c.get(CameraCharacteristics.SENSOR_ORIENTATION);
        int sensorOrientation = so != null ? so : 0;
        int rotation = (sensorOrientation - displayRotation + 360) % 360;
        // стол сжат ракурсом по вертикали дисплея; при повёрнутом сенсоре это горизонталь кадра — zxing там слабее
        transposeNext = rotation == 90 || rotation == 270;
        Integer tsrc = c.get(CameraCharacteristics.SENSOR_INFO_TIMESTAMP_SOURCE);
        realtimeTs = tsrc != null && tsrc == CameraCharacteristics.SENSOR_INFO_TIMESTAMP_SOURCE_REALTIME;
        Rect act = c.get(CameraCharacteristics.SENSOR_INFO_ACTIVE_ARRAY_SIZE);
        Rect pre = c.get(CameraCharacteristics.SENSOR_INFO_PRE_CORRECTION_ACTIVE_ARRAY_SIZE);
        if (act == null) act = new Rect(0, 0, size.getWidth(), size.getHeight());
        if (pre == null) pre = act;
        float[] cal = c.get(CameraCharacteristics.LENS_INTRINSIC_CALIBRATION);
        float[] dist = Build.VERSION.SDK_INT >= 28 ? c.get(CameraCharacteristics.LENS_DISTORTION) : null;
        boolean distOff = false;
        if (dist != null && Build.VERSION.SDK_INT >= 28) {
            int[] modes = c.get(CameraCharacteristics.DISTORTION_CORRECTION_AVAILABLE_MODES);
            distOff = modes != null && modes.length > 0;     // если коррекция есть, у неё всегда есть OFF
            boolean zero = true;
            for (float v : dist) zero &= v == 0;
            if (zero) dist = null;
        }
        String source;
        int w = size.getWidth(), h = size.getHeight();
        if (cal != null && cal.length >= 4 && cal[0] > 0 && cal[1] > 0) {
            source = "intrinsic";
            // калибровка задана в координатах матрицы до коррекции дисторсии
            Rect base = distOff || dist == null ? pre : act;
            double cx = cal[2] - (base.left - pre.left), cy = cal[3] - (base.top - pre.top);
            // Rokid отдаёт cx = cy = 0 (заполнен только фокус): центр не в средней части кадра — берём центр матрицы
            if (cx < base.width() * 0.3 || cx > base.width() * 0.7 || cy < base.height() * 0.3 || cy > base.height() * 0.7) {
                cx = base.width() / 2.0;
                cy = base.height() / 2.0;
                source = "intrinsic+center";
            }
            JSONArray raw = new JSONArray();
            for (float v : cal) raw.put(v);
            info.put("rawIntrinsic", raw).put("activeArray", act.toShortString()).put("preCorrectionArray", pre.toShortString());
            double[] d = distOff && dist != null ? new double[] {dist[0], dist[1], dist[2], dist[3], dist[4]} : null;
            camModel = MarkerPose.Camera.forOutput(cal[0], cal[1], cx, cy, base.width(), base.height(), w, h, d, rotation);
        } else {
            float[] fl = c.get(CameraCharacteristics.LENS_INFO_AVAILABLE_FOCAL_LENGTHS);
            SizeF phys = c.get(CameraCharacteristics.SENSOR_INFO_PHYSICAL_SIZE);
            Size pix = c.get(CameraCharacteristics.SENSOR_INFO_PIXEL_ARRAY_SIZE);
            double fx, fy;
            if (fl != null && fl.length > 0 && phys != null && pix != null && phys.getWidth() > 0) {
                source = "focal";
                fx = fl[0] / phys.getWidth() * pix.getWidth();
                fy = fl[0] / phys.getHeight() * pix.getHeight();
            } else {
                source = "fov109";
                double diag = Math.hypot(act.width(), act.height());
                fx = fy = diag / 2 / Math.tan(Math.toRadians(109 / 2.0));
            }
            camModel = MarkerPose.Camera.forOutput(fx, fy, act.width() / 2.0, act.height() / 2.0, act.width(), act.height(), w, h, null, rotation);
            distOff = false;
        }
        info.put("calibration", source).put("sensorOrientation", sensorOrientation).put("displayRotation", displayRotation)
                .put("rotation", rotation).put("fx", camModel.fx).put("fy", camModel.fy).put("cx", camModel.cx).put("cy", camModel.cy)
                .put("distortion", camModel.dist != null).put("realtimeTimestamps", realtimeTs);
        return distOff;
    }

    private static String pickCamera(CameraManager cm) throws CameraAccessException {
        String[] ids = cm.getCameraIdList();
        for (String id : ids) {
            Integer f = cm.getCameraCharacteristics(id).get(CameraCharacteristics.LENS_FACING);
            if (f != null && f == CameraCharacteristics.LENS_FACING_BACK) return id;
        }
        return ids.length > 0 ? ids[0] : null;
    }

    /** Около 1,2 Мп с пропорциями сенсора: лист с 60–80 см читается, кадр обрабатывается за десятки мс. */
    private static Size pickSize(CameraCharacteristics c) {
        StreamConfigurationMap map = c.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
        Rect act = c.get(CameraCharacteristics.SENSOR_INFO_ACTIVE_ARRAY_SIZE);
        double aspect = act != null ? (double) act.width() / act.height() : 4.0 / 3;
        Size best = new Size(640, 480);
        if (map == null) return best;
        Size[] sizes = map.getOutputSizes(ImageFormat.YUV_420_888);
        if (sizes == null || sizes.length == 0) return best;
        double target = 1280.0 * 960, bestScore = Double.MAX_VALUE;
        for (Size s : sizes) {
            double area = (double) s.getWidth() * s.getHeight();
            double score = Math.abs(area - target) / target + 3 * Math.abs((double) s.getWidth() / s.getHeight() - aspect);
            if (score < bestScore) {
                bestScore = score;
                best = s;
            }
        }
        return best;
    }

    private void onImage(ImageReader r) {
        Image img;
        try {
            img = r.acquireLatestImage();
        } catch (IllegalStateException e) {
            return;                 // reader уже закрыт при переподключении
        }
        if (img == null) return;
        lastFrameMs = SystemClock.uptimeMillis();
        if (!running || !busy.compareAndSet(false, true)) {
            img.close();
            return;
        }
        int w = img.getWidth(), h = img.getHeight();
        long ns;
        try {
            ns = realtimeTs ? img.getTimestamp() : SystemClock.elapsedRealtimeNanos() - 30_000_000L;
            Image.Plane plane = img.getPlanes()[0];
            ByteBuffer buf = plane.getBuffer();
            int rowStride = plane.getRowStride(), pixelStride = plane.getPixelStride();
            if (luma == null || luma.length != w * h) luma = new byte[w * h];
            if (pixelStride == 1 && rowStride == w) {
                buf.get(luma, 0, Math.min(luma.length, buf.remaining()));
            } else if (pixelStride == 1) {
                for (int j = 0; j < h; j++) {
                    buf.position(j * rowStride);
                    buf.get(luma, j * w, Math.min(w, buf.remaining()));
                }
            } else {
                for (int j = 0; j < h; j++) for (int i = 0; i < w; i++) luma[j * w + i] = buf.get(j * rowStride + i * pixelStride);
            }
        } catch (RuntimeException e) {
            busy.set(false);
            return;
        } finally {
            img.close();
        }
        try {
            process(w, h, ns);
        } catch (RuntimeException e) {
            Log.w(TAG, "кадр", e);
        } finally {
            busy.set(false);
        }
    }

    private void process(int w, int h, long ns) {
        frames++;
        Marker.Detection d = null;
        if (lastDet != null && ns - lastDetNs < 500_000_000L) {
            d = Marker.track(luma, w, h, lastDet);
            if (d != null) trackedCount++;
        }
        if (d == null) {                // первый захват: полный кадр, ориентации по очереди
            if (scratch == null || scratch.length != w * h) scratch = new byte[w * h];
            d = Marker.detect(luma, w, h, transposeNext, scratch);
            if (d == null) transposeNext = !transposeNext;
        }
        Marker mk = d != null ? Marker.parse(d.text) : null;
        if (mk == null) lastDet = null;
        QrListener ql = qrListener;
        if (mk == null && d != null && ql != null) ql.onQr(d.text);
        if (mk != null) {
            detections++;
            float[] obj = mk.modelPoints(d.dimension);
            int n = Math.min(d.points.length, obj.length) / 2;
            double[] img = new double[n * 2];
            for (int i = 0; i < n; i++) {
                double[] p = camModel.normalize(d.points[2 * i], d.points[2 * i + 1]);
                img[2 * i] = p[0];
                img[2 * i + 1] = p[1];
            }
            MarkerPose.Pose p = MarkerPose.solve(img, obj);
            if (p == null || p.error >= MAX_ERROR) lastDet = null;
            if (p != null && p.error < MAX_ERROR) {
                accepted++;
                lastDet = d;
                lastDetNs = ns;
                float[] eye = MarkerPose.toGlEye(p.camFromMarker);
                boolean world = gyro && rotNow != null;
                float[] in = eye;
                if (world) {
                    float[] devFromWorld = rotationAt(ns);
                    in = Mat4.mul(transpose(eyeFromWorld(devFromWorld)), eye);     // мир ← метка
                }
                if (world != poseInWorld) filter.reset();
                float[] f = filter.update(in, ns);
                marker = mk;
                poseInWorld = world;
                pose = f;
                seenNs = SystemClock.elapsedRealtimeNanos();
                try {
                    JSONArray px = new JSONArray();
                    for (float v : d.points) px.put(Math.round(v * 10) / 10.0);
                    info.put("lastText", d.text).put("lastError", p.error).put("lastPoints", d.points.length / 2).put("lastPx", px)
                            .put("lastT", new JSONArray().put(eye[12]).put(eye[13]).put(eye[14]));
                } catch (Exception ignored) {
                }
            }
        }
        long ms = SystemClock.uptimeMillis();
        if (ms - lastDebugMs > 2000) {
            lastDebugMs = ms;
            writeDebug();
        }
    }

    private void writeDebug() {
        if (debugFile == null) return;
        try {
            info.put("frames", frames).put("detections", detections).put("accepted", accepted).put("tracked", trackedCount).put("gyro", gyro)
                    .put("time", System.currentTimeMillis());
            float[] a = anchorNdc;
            info.put("anchorNdc", a == null ? JSONObject.NULL : new JSONArray().put(a[0]).put(a[1]).put(a[2]));
            File tmp = new File(debugFile.getPath() + ".tmp");
            try (FileOutputStream o = new FileOutputStream(tmp)) {
                o.write(info.toString(1).getBytes(StandardCharsets.UTF_8));
            }
            //noinspection ResultOfMethodCallIgnored
            tmp.renameTo(debugFile);
        } catch (Exception e) {
            Log.w(TAG, "ar.json", e);
        }
    }

    private void fail(String message) {
        Log.w(TAG, message);
        stop();
        if (listener != null) listener.onTrackerError(message);
    }

    void stop() {
        running = false;
        setGyro(false);
        Handler h = cam;
        if (h != null && thread != null && Thread.currentThread() != thread) {
            h.removeCallbacksAndMessages(null);
            h.post(this::closeCamera);          // камеру закрываем в её потоке
        } else {
            closeCamera();
        }
        cam = null;
        if (thread != null) thread.quitSafely();
        thread = null;
        pose = null;
    }

    // ---------- гироскоп ----------

    void setGyro(boolean on) {
        if (on == gyro) return;
        if (sensors == null) sensors = (SensorManager) ctx.getSystemService(Context.SENSOR_SERVICE);
        if (on) {
            Sensor s = sensors != null ? sensors.getDefaultSensor(Sensor.TYPE_GAME_ROTATION_VECTOR) : null;
            if (s == null && sensors != null) s = sensors.getDefaultSensor(Sensor.TYPE_ROTATION_VECTOR);
            if (s == null) {
                if (listener != null) listener.onTrackerError("У очков нет датчика ориентации, гироскоп выключен");
                return;
            }
            gyro = true;
            sensors.registerListener(this, s, SensorManager.SENSOR_DELAY_FASTEST);
        } else {
            gyro = false;
            if (sensors != null) sensors.unregisterListener(this);
            rotNow = null;
        }
    }

    @Override
    public void onSensorChanged(SensorEvent e) {
        float[] m = new float[16];
        SensorManager.getRotationMatrixFromVector(m, e.values);
        // массив построчный «мир ← устройство»; прочитанный по столбцам, он и есть «устройство ← мир»
        synchronized (rotTs) {
            rotHead = (rotHead + 1) % rotTs.length;
            rotTs[rotHead] = e.timestamp;
            rotM[rotHead] = m;
        }
        rotNow = m;
    }

    @Override
    public void onAccuracyChanged(Sensor sensor, int accuracy) {
    }

    /** «Устройство ← мир» на момент ns (ближайший отсчёт датчика). */
    private float[] rotationAt(long ns) {
        synchronized (rotTs) {
            float[] best = rotNow;
            long bestD = Long.MAX_VALUE;
            for (int i = 0; i < rotTs.length; i++) {
                if (rotM[i] == null) continue;
                long d = Math.abs(rotTs[i] - ns);
                if (d < bestD) {
                    bestD = d;
                    best = rotM[i];
                }
            }
            return best;
        }
    }

    /** «Глаз ← мир»: оси датчика совпадают с дисплеем (X вправо, Y вверх, Z к глазу), с учётом поворота экрана. */
    private float[] eyeFromWorld(float[] devFromWorld) {
        if (displayRotation == 0) return devFromWorld;
        float[] rz = new float[16];
        double a = Math.toRadians(displayRotation);
        rz[0] = (float) Math.cos(a);
        rz[1] = (float) Math.sin(a);
        rz[4] = -rz[1];
        rz[5] = rz[0];
        rz[10] = rz[15] = 1;
        return Mat4.mul(rz, devFromWorld);
    }

    private static float[] transpose(float[] m) {
        float[] r = new float[16];
        for (int c = 0; c < 4; c++) for (int k = 0; k < 4; k++) r[c * 4 + k] = m[k * 4 + c];
        return r;
    }
}

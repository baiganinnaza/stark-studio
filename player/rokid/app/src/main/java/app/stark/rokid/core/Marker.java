package app.stark.rokid.core;

import com.google.zxing.DecodeHintType;
import com.google.zxing.LuminanceSource;
import com.google.zxing.NotFoundException;
import com.google.zxing.PlanarYUVLuminanceSource;
import com.google.zxing.ResultPoint;
import com.google.zxing.ReaderException;
import com.google.zxing.common.BitMatrix;
import com.google.zxing.common.DetectorResult;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.decoder.Decoder;
import com.google.zxing.qrcode.detector.Detector;

import java.util.EnumMap;
import java.util.Map;

/**
 * Метка Stark: QR-код на листе A4, к которому привязана модель на столе.
 *
 * Текст кода: {@code STARK:A4:<сторона QR, мм>:<смещение места сборки от центра QR, мм>}, например
 * {@code STARK:A4:140:135}. Система координат метки (мм): начало в центре QR, X вправо (к правому
 * верхнему квадрату), Y вниз по листу (к левому нижнему квадрату, к человеку), Z = X × Y, в стол.
 * Лист A4 книжный: центр QR в 95 мм от верхнего края, место сборки ниже на {@link #anchorMm}.
 */
public final class Marker {
    public static final String PREFIX = "STARK:";
    public static final float A4_W = 210, A4_H = 297, A4_QR_TOP = 95;
    /** Лист, который печатаем по умолчанию (player/rokid/marker/stark-a4.pdf). */
    public static final String DEFAULT_TEXT = "STARK:A4:140:135";

    public final String text;
    public final float sideMm, anchorMm;
    public final boolean a4;

    private Marker(String text, float sideMm, float anchorMm, boolean a4) {
        this.text = text;
        this.sideMm = sideMm;
        this.anchorMm = anchorMm;
        this.a4 = a4;
    }

    /** Разобрать текст QR; null, если это не метка Stark (например, QR подключения к Studio). */
    public static Marker parse(String text) {
        if (text == null || !text.toUpperCase().startsWith(PREFIX)) return null;
        String[] f = text.trim().split(":");
        if (f.length < 3) return null;
        try {
            float side = Float.parseFloat(f[2]);
            float anchor = f.length > 3 ? Float.parseFloat(f[3]) : 0;
            if (side < 20 || side > 1000 || Math.abs(anchor) > 2000) return null;
            return new Marker(text, side, anchor, "A4".equalsIgnoreCase(f[1]));
        } catch (NumberFormatException e) {
            return null;
        }
    }

    /**
     * Точки, которые находит zxing, в координатах метки (мм), в его порядке: левый нижний, левый верхний,
     * правый верхний квадрат и выравнивающий узор (у версий 2+ он в модуле N−7 по обеим осям).
     * Центр модуля i: i + 0,5; центр квадрата поиска: модуль 3,5.
     */
    public float[] modelPoints(int dimension) {
        float m = sideMm / dimension, c = dimension / 2f;
        float lo = (3.5f - c) * m, hi = (dimension - 3.5f - c) * m, al = (dimension - 6.5f - c) * m;
        return new float[] {lo, hi, lo, lo, hi, lo, al, al};
    }

    /** Найденный в кадре код: текст, размер в модулях и точки в пикселях кадра (x, y парами). */
    public static final class Detection {
        public final String text;
        public final int dimension;
        public final float[] points;       // 6 или 8 чисел: BL, TL, TR[, выравнивающий]

        public Detection(String text, int dimension, float[] points) {
            this.text = text;
            this.dimension = dimension;
            this.points = points;
        }
    }

    private static final Map<DecodeHintType, Object> HINTS = new EnumMap<>(DecodeHintType.class);

    static {
        HINTS.put(DecodeHintType.TRY_HARDER, Boolean.TRUE);    // каждая строка кадра: код под углом и издалека
    }

    /**
     * Найти и прочитать QR в яркостном кадре (плоскость Y из YUV). null, если кода нет.
     * Центры квадратов zxing оценивает с точностью около полпикселя; они уточняются по центроиду
     * тёмного ядра каждого узора (субпиксельно), иначе при взгляде сверху наклон листа «гуляет».
     */
    public static Detection detect(byte[] luma, int w, int h) {
        return detect(luma, w, h, false, null);
    }

    /**
     * То же в транспонированном кадре (оси X и Y меняются местами). zxing отвергает квадраты поиска,
     * сжатые ракурсом по горизонтали больше чем на ~40% относительно вертикали, поэтому лист, сжатый
     * по горизонтали кадра (сенсор повёрнут на 90°), ищется в транспонированном кадре. Транспонирование —
     * зеркало: после возврата точек в исходный кадр левый нижний и правый верхний квадраты меняются ролями.
     * {@code scratch} — буфер под транспонированный кадр (w·h байт), чтобы не выделять память на каждый кадр.
     */
    public static Detection detect(byte[] luma, int w, int h, boolean transpose, byte[] scratch) {
        if (!transpose) return detectRaw(luma, w, h);
        byte[] t = scratch != null && scratch.length >= w * h ? scratch : new byte[w * h];
        for (int y = 0; y < h; y++) {
            int row = y * w;
            for (int x = 0; x < w; x++) t[x * h + y] = luma[row + x];
        }
        Detection d = detectRaw(t, h, w);
        if (d == null) return null;
        float[] p = d.points;
        for (int i = 0; i < p.length; i += 2) {
            float x = p[i];
            p[i] = p[i + 1];
            p[i + 1] = x;
        }
        for (int k = 0; k < 2; k++) {
            float v = p[k];
            p[k] = p[4 + k];
            p[4 + k] = v;
        }
        return d;
    }

    static final int RECT_PX = 6, RECT_QUIET = 4;       // ректификация: пикселей на модуль, модулей тихой зоны

    /**
     * Слежение за уже найденным кодом: область вокруг прошлых точек разворачивается гомографией в ровный
     * фронтальный квадрат (6 px на модуль), и код ищется в нём. Там он прямой и не сжат ракурсом, поэтому
     * читается и по диагонали, и под острым углом, где zxing на полном кадре сдаётся; к тому же это
     * в десятки раз быстрее. Найденные точки возвращаются в кадр тем же преобразованием — без потери точности.
     */
    public static Detection track(byte[] luma, int w, int h, Detection prev) {
        if (prev == null) return null;
        int dim = prev.dimension;
        float[] pp = prev.points;
        double[] img = new double[8], mod = new double[8];
        double lo = 3.5, hi = dim - 3.5, al = dim - 6.5;
        double[] ref = {lo, hi, lo, lo, hi, lo, al, al};
        for (int i = 0; i < 6; i++) {
            img[i] = pp[i];
            mod[i] = ref[i];
        }
        if (pp.length >= 8) {
            img[6] = pp[6];
            img[7] = pp[7];
            mod[6] = al;
            mod[7] = al;
        } else {                // нет выравнивающего узора: правый нижний угол параллелограммом
            img[6] = pp[4] + pp[0] - pp[2];
            img[7] = pp[5] + pp[1] - pp[3];
            mod[6] = hi;
            mod[7] = hi;
        }
        double[] g = MarkerPose.homography(mod, img);           // модули → пиксели кадра
        if (g == null) return null;
        int side = (dim + 2 * RECT_QUIET) * RECT_PX;
        byte[] rect = new byte[side * side];
        for (int j = 0; j < side; j++) {
            for (int i = 0; i < side; i++) {
                double[] q = apply(g, (i + 0.5) / RECT_PX - RECT_QUIET, (j + 0.5) / RECT_PX - RECT_QUIET);
                rect[j * side + i] = (byte) sample(luma, w, h, q[0], q[1]);
            }
        }
        Detection d = detectRaw(rect, side, side);
        if (d == null || d.dimension != dim) return null;
        float[] p = d.points;
        for (int k = 0; k < p.length; k += 2) {
            double[] q = apply(g, p[k] / RECT_PX - RECT_QUIET, p[k + 1] / RECT_PX - RECT_QUIET);
            p[k] = (float) q[0];
            p[k + 1] = (float) q[1];
        }
        return d;
    }

    private static double[] apply(double[] g, double x, double y) {
        double z = g[6] * x + g[7] * y + 1;
        return new double[] {(g[0] * x + g[1] * y + g[2]) / z, (g[3] * x + g[4] * y + g[5]) / z};
    }

    /** Билинейная выборка яркости; за краем кадра — белое (как тихая зона). */
    private static int sample(byte[] luma, int w, int h, double x, double y) {
        x -= 0.5;
        y -= 0.5;
        int x0 = (int) Math.floor(x), y0 = (int) Math.floor(y);
        if (x0 < 0 || y0 < 0 || x0 + 1 >= w || y0 + 1 >= h) return 255;
        double fx = x - x0, fy = y - y0;
        int a = luma[y0 * w + x0] & 0xFF, b = luma[y0 * w + x0 + 1] & 0xFF;
        int c = luma[(y0 + 1) * w + x0] & 0xFF, d = luma[(y0 + 1) * w + x0 + 1] & 0xFF;
        return (int) Math.round((a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy);
    }

    private static Detection detectRaw(byte[] luma, int w, int h) {
        LuminanceSource src = new PlanarYUVLuminanceSource(luma, w, h, 0, 0, w, h, false);
        try {
            BitMatrix bits = new HybridBinarizer(src).getBlackMatrix();
            DetectorResult dr = new Detector(bits).detect(HINTS);
            String text = new Decoder().decode(dr.getBits()).getText();
            ResultPoint[] rp = dr.getPoints();
            int n = Math.min(rp.length, 4);
            if (n < 3) return null;
            float[] pts = new float[n * 2];
            for (int i = 0; i < n; i++) {
                pts[i * 2] = rp[i].getX();
                pts[i * 2 + 1] = rp[i].getY();
            }
            int dim = dr.getBits().getWidth();
            double module = (Math.hypot(pts[4] - pts[2], pts[5] - pts[3]) + Math.hypot(pts[0] - pts[2], pts[1] - pts[3])) / 2 / (dim - 7);
            for (int i = 0; i < n; i++) refine(luma, w, h, pts, i, module, i < 3 ? 2.0 : 0.9);
            return new Detection(text, dim, pts);
        } catch (NotFoundException e) {
            return null;
        } catch (ReaderException | RuntimeException e) {
            return null;            // код виден, но не читается (смазан, под углом)
        }
    }

    /**
     * Центр тёмного ядра узора вокруг точки i: квадрат 3×3 модуля у квадрата поиска (reach 2),
     * один модуль у выравнивающего (reach 0,9). Заливка от самого тёмного пикселя у центра, взвешенный
     * центроид. Если ядро не похоже на ожидаемое (смаз, блик), точка zxing остаётся как есть.
     */
    static void refine(byte[] luma, int w, int h, float[] pts, int i, double module, double reach) {
        double px = pts[2 * i], py = pts[2 * i + 1];
        int r = (int) Math.ceil(module * (reach + 1.2)), lim = (int) Math.ceil(module * reach);
        int x0 = (int) Math.round(px), y0 = (int) Math.round(py);
        if (module < 2 || x0 - r < 0 || y0 - r < 0 || x0 + r >= w || y0 + r >= h) return;
        int lo = 255, hi = 0;
        for (int y = y0 - r; y <= y0 + r; y++)
            for (int x = x0 - r; x <= x0 + r; x++) {
                int v = luma[y * w + x] & 0xFF;
                lo = Math.min(lo, v);
                hi = Math.max(hi, v);
            }
        if (hi - lo < 40) return;
        int thr = (lo + hi) / 2, seed = -1, seedV = 256, c = (int) Math.max(1, module * 0.6);
        for (int y = y0 - c; y <= y0 + c; y++)
            for (int x = x0 - c; x <= x0 + c; x++) {
                int v = luma[y * w + x] & 0xFF;
                if (v < seedV) {
                    seedV = v;
                    seed = y * w + x;
                }
            }
        if (seedV >= thr) return;
        int side = 2 * lim + 1;
        boolean[] seen = new boolean[side * side];
        int[] stack = new int[side * side];
        int sp = 0;
        stack[sp++] = seed;
        seen[(seed / w - y0 + lim) * side + (seed % w - x0 + lim)] = true;
        double sw = 0, sx = 0, sy = 0;
        int count = 0;
        while (sp > 0) {
            int q = stack[--sp], qx = q % w, qy = q / w;
            double wt = thr - (luma[q] & 0xFF);
            sw += wt;
            sx += wt * qx;
            sy += wt * qy;
            count++;
            for (int k = 0; k < 4; k++) {
                int nx = qx + (k == 0 ? 1 : k == 1 ? -1 : 0), ny = qy + (k == 2 ? 1 : k == 3 ? -1 : 0);
                if (Math.abs(nx - x0) > lim || Math.abs(ny - y0) > lim) {
                    if ((luma[ny * w + nx] & 0xFF) < thr) return;   // ядро упёрлось в край окна: узор не отделён
                    continue;
                }
                int idx = (ny - y0 + lim) * side + (nx - x0 + lim);
                if (seen[idx] || (luma[ny * w + nx] & 0xFF) >= thr) continue;
                seen[idx] = true;
                stack[sp++] = ny * w + nx;
            }
        }
        double core = reach > 1.5 ? 9 : 1;            // площадь ядра в модулях
        if (sw <= 0 || count < core * module * module * 0.3 || count > core * module * module * 2.5) return;
        double nx = sx / sw, ny = sy / sw;
        if (Math.hypot(nx - px, ny - py) > module) return;
        pts[2 * i] = (float) nx;
        pts[2 * i + 1] = (float) ny;
    }
}

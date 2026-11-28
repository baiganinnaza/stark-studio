package app.stark.rokid.core;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import com.google.zxing.qrcode.encoder.ByteMatrix;

import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;

import org.junit.Test;

/**
 * Метка листа от начала до конца: синтетическая камера снимает лист A4 с QR с разных сторон,
 * zxing находит код, {@link MarkerPose} восстанавливает позу — она должна совпасть с истинной.
 */
public class MarkerTest {
    static final int W = 1280, H = 960;
    static final double FX = 800, FY = 800, CX = 640, CY = 480;

    @Test
    public void parsesStarkMarkersOnly() {
        Marker m = Marker.parse(Marker.DEFAULT_TEXT);
        assertNotNull(m);
        assertEquals(140f, m.sideMm, 0);
        assertEquals(135f, m.anchorMm, 0);
        assertTrue(m.a4);
        assertNull(Marker.parse("stark://link?host=1.2.3.4"));
        assertNull(Marker.parse("https://example.com"));
        assertNull(Marker.parse("STARK:A4:abc"));
        float[] p = m.modelPoints(25);       // BL, TL, TR, выравнивающий; модуль 5,6 мм
        assertEquals(-50.4f, p[0], 1e-3f);
        assertEquals(50.4f, p[1], 1e-3f);
        assertEquals(33.6f, p[6], 1e-3f);
    }

    /** Взгляд на лист сверху, под углом и сбоку, в том числе с противоположной стороны стола. */
    @Test
    public void recoversPoseFromAllSides() throws Exception {
        ByteMatrix qr = MarkerSheet.matrix(Marker.DEFAULT_TEXT);
        Marker mk = Marker.parse(Marker.DEFAULT_TEXT);
        double[][] views = {    // расстояние мм, высота над столом °, азимут °, цель на листе (x, y мм)
            {550, 88, 90, 0, 0},
            {600, 60, 90, 0, 60},
            {650, 45, 90, 0, 90},
            {600, 50, 0, 0, 80},
            {600, 50, 180, 20, 80},
            {650, 55, 270, 0, 100},     // со стороны верхнего края листа: QR «вверх ногами»
            {600, 50, 125, -30, 60},     // почти по диагонали; ровно 45° к коду без истории zxing не берёт — см. слежение ниже
            {450, 70, 30, 30, 40},
        };
        for (double[] v : views) {
            double[][] r = new double[3][3];
            double[] t = new double[3];
            lookAt(v[0], v[1], v[2], v[3], v[4], r, t);
            for (int rot : new int[] {0, 90}) {
                byte[] img = render(qr, mk, r, t, rot);
                int iw = rot == 90 ? H : W, ih = rot == 90 ? W : H;
                String tag = "вид " + java.util.Arrays.toString(v) + " поворот " + rot;
                MarkerPose.Camera cam = rot == 90
                        ? new MarkerPose.Camera(FY, FX, CY, CX, null, 90)
                        : new MarkerPose.Camera(FX, FY, CX, CY, null, 0);
                float[] m = null;
                for (boolean tr : new boolean[] {false, true}) {
                    Marker.Detection d = Marker.detect(img, iw, ih, tr, null);
                    if (d == null) continue;
                    assertEquals(Marker.DEFAULT_TEXT, d.text);
                    assertEquals(25, d.dimension);
                    float[] obj = mk.modelPoints(d.dimension);
                    int n = Math.min(d.points.length, obj.length) / 2;
                    double[] norm = new double[n * 2];
                    for (int i = 0; i < n; i++) {
                        double[] q = cam.normalize(d.points[2 * i], d.points[2 * i + 1]);
                        norm[2 * i] = q[0];
                        norm[2 * i + 1] = q[1];
                    }
                    MarkerPose.Pose p = MarkerPose.solve(norm, obj);
                    String tt = tag + (tr ? " (транспонирован)" : "");
                    assertNotNull("поза не найдена: " + tt, p);
                    assertTrue("ошибка перепроекции " + p.error + ": " + tt, p.error < 0.004);
                    float[] pm = p.camFromMarker;
                    double dt = Math.sqrt(sq(pm[12] * 1000 - t[0]) + sq(pm[13] * 1000 - t[1]) + sq(pm[14] * 1000 - t[2]));
                    double cos = 0;
                    for (int c = 0; c < 3; c++) for (int k = 0; k < 3; k++) cos += pm[c * 4 + k] * r[k][c];
                    double ang = Math.toDegrees(Math.acos(Math.max(-1, Math.min(1, (cos - 1) / 2))));
                    System.out.printf("%s: сдвиг %.1f мм, поворот %.2f°, точек %d, ошибка %.5f%n", tt, dt, ang, n, p.error);
                    assertTrue("сдвиг " + dt + " мм: " + tt, dt < 0.02 * v[0]);
                    assertTrue("поворот " + ang + "°: " + tt, ang < 2.5);
                    m = pm;
                }
                if (m == null) dump(img, iw, ih);
                assertNotNull("код не найден ни в одной ориентации: " + tag, m);
                // место сборки на столе: модель стоит на листе, «вверх» модели — от стола к камере
                float[] eye = MarkerPose.toGlEye(m);
                float[] full = Mat4.mul(eye, MarkerPose.markerFromModel(mk, 1, false));
                float[] up = Mat4.applyDir(full, 0, 1, 0);
                float[] toEye = Mat4.apply(full, 0, 0, 0);
                assertTrue("модель вверх ногами: " + tag, up[0] * -toEye[0] + up[1] * -toEye[1] + up[2] * -toEye[2] > 0);
            }
        }
    }

    /**
     * Человек обходит стол: камера по кругу шагами по 5° на высоте 55°, затем опускается до 40°.
     * Полный кадр не берёт код по диагонали и под острым углом; слежение (ректификация по прошлым
     * точкам) должно держать его на каждом шаге.
     */
    @Test
    public void tracksWhileWalkingAroundTheTable() throws Exception {
        ByteMatrix qr = MarkerSheet.matrix(Marker.DEFAULT_TEXT);
        Marker mk = Marker.parse(Marker.DEFAULT_TEXT);
        Marker.Detection prev = null;
        int full = 0, tracked = 0;
        double worstAng = 0, worstT = 0;
        MarkerPose.Camera cam = new MarkerPose.Camera(FX, FY, CX, CY, null, 0);
        java.util.List<double[]> path = new java.util.ArrayList<>();
        for (int az = 90; az <= 450; az += 5) path.add(new double[] {600, 55, az});
        for (int el = 55; el >= 40; el -= 3) path.add(new double[] {600, el, 450});
        for (double[] v : path) {
            double[][] r = new double[3][3];
            double[] t = new double[3];
            lookAt(v[0], v[1], v[2], 0, 40, r, t);
            byte[] img = render(qr, mk, r, t, 0);
            Marker.Detection d = Marker.track(img, W, H, prev);
            if (d != null) tracked++;
            else {
                d = Marker.detect(img, W, H, false, null);
                if (d == null) d = Marker.detect(img, W, H, true, null);
                if (d != null) full++;
            }
            if (d == null) dump(img, W, H);
            assertNotNull("потерян на высоте " + v[1] + "°, азимуте " + v[2] + "°", d);
            float[] obj = mk.modelPoints(d.dimension);
            int n = Math.min(d.points.length, obj.length) / 2;
            double[] norm = new double[n * 2];
            for (int i = 0; i < n; i++) {
                double[] q = cam.normalize(d.points[2 * i], d.points[2 * i + 1]);
                norm[2 * i] = q[0];
                norm[2 * i + 1] = q[1];
            }
            MarkerPose.Pose p = MarkerPose.solve(norm, obj);
            assertNotNull(p);
            float[] pm = p.camFromMarker;
            double cos = 0;
            for (int c = 0; c < 3; c++) for (int k = 0; k < 3; k++) cos += pm[c * 4 + k] * r[k][c];
            worstAng = Math.max(worstAng, Math.toDegrees(Math.acos(Math.max(-1, Math.min(1, (cos - 1) / 2)))));
            worstT = Math.max(worstT, Math.sqrt(sq(pm[12] * 1000 - t[0]) + sq(pm[13] * 1000 - t[1]) + sq(pm[14] * 1000 - t[2])));
            prev = d;
        }
        System.out.printf("обход: слежение %d, полный кадр %d, худший поворот %.2f°, худший сдвиг %.1f мм%n", tracked, full, worstAng, worstT);
        assertTrue(worstAng < 2.5 && worstT < 12);
        assertTrue("слежение должно работать почти всегда", tracked >= path.size() - 2);
    }

    @Test
    public void filterDampsJitterAndRejectsSingleJumps() {
        MarkerPose.Filter f = new MarkerPose.Filter();
        float[] a = Mat4.identity();
        a[14] = -0.5f;
        f.update(a, 0);
        float[] b = a.clone();
        b[12] = 0.002f;                       // дрожание 2 мм
        float[] out = f.update(b, 50_000_000L);
        assertTrue(out[12] > 0 && out[12] < 0.001f);
        float[] jump = a.clone();
        jump[12] = 0.3f;                      // одиночный скачок на 30 см
        out = f.update(jump, 100_000_000L);
        assertTrue(out[12] < 0.01f);
        out = f.update(jump, 150_000_000L);   // подтвердился — принимаем
        assertEquals(0.3f, out[12], 1e-4f);
    }

    @Test
    public void writesA4Sheet() throws Exception {
        String svg = MarkerSheet.svg(Marker.DEFAULT_TEXT);
        assertTrue(svg.contains("width=\"210mm\" height=\"297mm\""));
        String dir = System.getProperty("stark.markerOut");
        if (dir == null) return;
        File out = new File(dir, "stark-a4.svg");
        out.getParentFile().mkdirs();
        Files.write(out.toPath(), svg.getBytes(StandardCharsets.UTF_8));
    }

    // ---------- синтетическая камера ----------

    /** Кадр, где код не нашёлся, в app/build/marker/miss.pgm — для разбора. */
    static void dump(byte[] img, int w, int h) throws Exception {
        String dir = System.getProperty("stark.markerOut");
        if (dir == null) return;
        byte[] head = ("P5\n" + w + " " + h + "\n255\n").getBytes(StandardCharsets.US_ASCII);
        byte[] pgm = new byte[head.length + img.length];
        System.arraycopy(head, 0, pgm, 0, head.length);
        System.arraycopy(img, 0, pgm, head.length, img.length);
        File f = new File(dir, "miss.pgm");
        f.getParentFile().mkdirs();
        Files.write(f.toPath(), pgm);
    }

    static double sq(double x) {
        return x * x;
    }

    /** Камера в точке на расстоянии dist от цели, на высоте el° над столом, с азимута az°; R, t: камера ← метка (мм). */
    static void lookAt(double dist, double el, double az, double tx, double ty, double[][] r, double[] t) {
        double e = Math.toRadians(el), a = Math.toRadians(az);
        double[] target = {tx, ty, 0};
        double[] c = {tx + dist * Math.cos(e) * Math.cos(a), ty + dist * Math.cos(e) * Math.sin(a), -dist * Math.sin(e)};
        double[] f = unit(sub(target, c)), up = {0, 0, -1};
        double[] right = unit(cross(f, up));
        if (Double.isNaN(right[0])) right = new double[] {1, 0, 0};
        double[] down = cross(f, right);
        r[0] = right;
        r[1] = down;
        r[2] = f;
        for (int i = 0; i < 3; i++) t[i] = -(r[i][0] * c[0] + r[i][1] * c[1] + r[i][2] * c[2]);
    }

    /**
     * Кадр яркости: белый лист A4 на сером столе, QR по разметке {@link Marker}. rot = 90 — сенсор
     * повёрнут: кадр надо повернуть на 90° по часовой, чтобы получить вид «как на дисплее».
     */
    static byte[] render(ByteMatrix qr, Marker mk, double[][] r, double[] t, int rot) {
        int w = rot == 90 ? H : W, h = rot == 90 ? W : H;
        double fx = rot == 90 ? FY : FX, fy = rot == 90 ? FX : FY, cx = rot == 90 ? CY : CX, cy = rot == 90 ? CX : CY;
        byte[] img = new byte[w * h];
        int n = qr.getWidth();
        double mod = mk.sideMm / n;
        // R^T t и R^T d: точка луча на плоскости метки z = 0
        double[] rt = new double[3];
        for (int k = 0; k < 3; k++) rt[k] = r[0][k] * t[0] + r[1][k] * t[1] + r[2][k] * t[2];
        for (int v = 0; v < h; v++) {
            for (int u = 0; u < w; u++) {
                int sum = 0;
                for (int sy = 0; sy < 2; sy++) {
                    for (int sx = 0; sx < 2; sx++) {
                        double xs = (u + 0.25 + 0.5 * sx - cx) / fx, ys = (v + 0.25 + 0.5 * sy - cy) / fy;
                        double xd = xs, yd = ys;
                        if (rot == 90) {         // как MarkerPose.Camera.normalize при rotation = 90
                            xd = -ys;
                            yd = xs;
                        }
                        double[] d = {xd, yd, 1};
                        double dz = r[0][2] * d[0] + r[1][2] * d[1] + r[2][2] * d[2];
                        int lum = 60;
                        if (dz * rt[2] > 0) {
                            double s = rt[2] / dz;
                            double mx = 0, my = 0;
                            for (int k = 0; k < 3; k++) {
                                double pk = s * d[k] - t[k];
                                mx += r[k][0] * pk;
                                my += r[k][1] * pk;
                            }
                            boolean sheet = mx > -Marker.A4_W / 2 && mx < Marker.A4_W / 2
                                    && my > -Marker.A4_QR_TOP && my < Marker.A4_H - Marker.A4_QR_TOP;
                            if (sheet) {
                                lum = 215;
                                int qx = (int) Math.floor(mx / mod + n / 2.0), qy = (int) Math.floor(my / mod + n / 2.0);
                                if (qx >= 0 && qy >= 0 && qx < n && qy < n && qr.get(qx, qy) == 1) lum = 25;
                            }
                        }
                        sum += lum;
                    }
                }
                img[v * w + u] = (byte) (sum / 4);
            }
        }
        return img;
    }

    static double[] sub(double[] a, double[] b) {
        return new double[] {a[0] - b[0], a[1] - b[1], a[2] - b[2]};
    }

    static double[] cross(double[] a, double[] b) {
        return new double[] {a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]};
    }

    static double[] unit(double[] a) {
        double n = Math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2]);
        return new double[] {a[0] / n, a[1] / n, a[2] / n};
    }
}

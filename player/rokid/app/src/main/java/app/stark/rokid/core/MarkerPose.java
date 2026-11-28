package app.stark.rokid.core;

/**
 * Положение метки (листа с QR) относительно камеры очков по четырём точкам кода.
 *
 * Камера в соглашении компьютерного зрения: X вправо, Y вниз, Z вперёд; результат — матрица 4×4
 * по столбцам «камера ← метка» в метрах. {@link #toGlEye} переводит её в систему глаза OpenGL
 * (Y вверх, Z назад). Без Android, чтобы проверяться в JVM-тестах на синтетических кадрах.
 */
public final class MarkerPose {
    private MarkerPose() {}

    /** Внутренние параметры камеры в пикселях кадра (ориентация сенсора) и поворот кадра к дисплею. */
    public static final class Camera {
        public final double fx, fy, cx, cy;
        public final double[] dist;         // k1, k2, k3, p1, p2 (LENS_DISTORTION) или null
        public final int rotation;          // 0/90/180/270: поворот кадра по часовой, чтобы верх совпал с дисплеем

        public Camera(double fx, double fy, double cx, double cy, double[] dist, int rotation) {
            this.fx = fx;
            this.fy = fy;
            this.cx = cx;
            this.cy = cy;
            this.dist = dist;
            this.rotation = ((rotation % 360) + 360) % 360;
        }

        /**
         * Параметры, заданные для активной матрицы сенсора (aw × ah), пересчитать на кадр w × h:
         * камера вырезает из матрицы наибольшую область с пропорциями кадра по центру и масштабирует.
         */
        public static Camera forOutput(double fx, double fy, double cx, double cy, double aw, double ah,
                                       int w, int h, double[] dist, int rotation) {
            double cw = aw, ch = ah;
            if (aw / ah > (double) w / h) cw = ah * w / h;
            else ch = aw * h / w;
            double s = w / cw;
            return new Camera(fx * s, fy * s, (cx - (aw - cw) / 2) * s, (cy - (ah - ch) / 2) * s, dist, rotation);
        }

        /** Пиксель кадра → нормализованная точка (x/z, y/z) без дисторсии, повёрнутая к дисплею. */
        public double[] normalize(double u, double v) {
            double xd = (u - cx) / fx, yd = (v - cy) / fy, x = xd, y = yd;
            if (dist != null && dist.length >= 5) {
                for (int i = 0; i < 8; i++) {       // обратная модель Брауна итерациями
                    double r2 = x * x + y * y;
                    double rad = 1 + dist[0] * r2 + dist[1] * r2 * r2 + dist[2] * r2 * r2 * r2;
                    double dx = dist[3] * 2 * x * y + dist[4] * (r2 + 2 * x * x);
                    double dy = dist[4] * 2 * x * y + dist[3] * (r2 + 2 * y * y);
                    x = (xd - dx) / rad;
                    y = (yd - dy) / rad;
                }
            }
            switch (rotation) {
                case 90: return new double[] {-y, x};
                case 180: return new double[] {-x, -y};
                case 270: return new double[] {y, -x};
                default: return new double[] {x, y};
            }
        }
    }

    /** Поза метки: матрица «камера ← метка» (метры) и средняя ошибка перепроекции (нормализованные ед.). */
    public static final class Pose {
        public final float[] camFromMarker;
        public final double error;

        Pose(float[] m, double error) {
            this.camFromMarker = m;
            this.error = error;
        }
    }

    /**
     * Поза по точкам кода. {@code img} — нормализованные точки (x, y парами), {@code obj} — те же точки
     * на листе (мм, z = 0). Нужно 3 или 4 точки; при трёх четвёртая достраивается параллелограммом.
     */
    public static Pose solve(double[] img, float[] obj) {
        int n = Math.min(img.length, obj.length) / 2;
        if (n < 3) return null;
        double[] p = new double[8], q = new double[8];
        for (int i = 0; i < 2 * Math.min(n, 4); i++) {
            p[i] = obj[i];
            q[i] = img[i];
        }
        if (n == 3) {           // BL, TL, TR → правый нижний угол = TR + BL − TL
            for (int k = 0; k < 2; k++) {
                p[6 + k] = p[4 + k] + p[k] - p[2 + k];
                q[6 + k] = q[4 + k] + q[k] - q[2 + k];
            }
        }
        double[] h = homography(p, q);
        if (h == null) return null;
        double[] c1 = {h[0], h[3], h[6]}, c2 = {h[1], h[4], h[7]}, c3 = {h[2], h[5], 1};
        double lam = 2 / (norm(c1) + norm(c2));
        if (c3[2] * lam < 0) lam = -lam;
        double[] a = scale(c1, lam), b = scale(c2, lam), t = scale(c3, lam);
        double[][] r = orthonormal(a, b);
        if (r == null || t[2] <= 0) return null;
        // уточнение по ошибке перепроекции (Гаусс — Ньютон, 6 параметров)
        double[] rv = new double[3];
        for (int it = 0; it < 6; it++) {
            double[] res = residuals(r, t, p, q, 4);
            double[][] jac = new double[8][6];
            for (int k = 0; k < 6; k++) {
                double eps = k < 3 ? 1e-5 : 1e-4 * Math.max(1, Math.abs(t[2]));
                double[][] r2 = r;
                double[] t2 = t.clone();
                if (k < 3) {
                    rv[0] = rv[1] = rv[2] = 0;
                    rv[k] = eps;
                    r2 = mul(rodrigues(rv), r);
                } else t2[k - 3] += eps;
                double[] res2 = residuals(r2, t2, p, q, 4);
                for (int i = 0; i < 8; i++) jac[i][k] = (res2[i] - res[i]) / eps;
            }
            double[] d = leastSquares(jac, res);
            if (d == null) break;
            rv[0] = -d[0];
            rv[1] = -d[1];
            rv[2] = -d[2];
            r = mul(rodrigues(rv), r);
            t[0] -= d[3];
            t[1] -= d[4];
            t[2] -= d[5];
            if (Math.abs(d[0]) + Math.abs(d[1]) + Math.abs(d[2]) < 1e-7) break;
        }
        if (t[2] <= 0) return null;
        double[] res = residuals(r, t, p, q, n == 3 ? 3 : 4);
        double err = 0;
        for (int i = 0; i < res.length / 2; i++) err += Math.hypot(res[2 * i], res[2 * i + 1]);
        err /= res.length / 2.0;
        float[] m = new float[16];
        for (int col = 0; col < 3; col++) for (int row = 0; row < 3; row++) m[col * 4 + row] = (float) r[row][col];
        m[12] = (float) (t[0] / 1000);
        m[13] = (float) (t[1] / 1000);
        m[14] = (float) (t[2] / 1000);
        m[15] = 1;
        return new Pose(m, err);
    }

    /** Камера компьютерного зрения (Y вниз, Z вперёд) → глаз OpenGL (Y вверх, Z назад). */
    public static float[] toGlEye(float[] camFromX) {
        float[] m = camFromX.clone();
        for (int c = 0; c < 4; c++) {
            m[c * 4 + 1] = -m[c * 4 + 1];
            m[c * 4 + 2] = -m[c * 4 + 2];
        }
        return m;
    }

    /**
     * «Метка ← модель»: glTF (метры, Y вверх, +Z к зрителю) на лист. Верх модели — от стола (−Z метки),
     * перед модели (+Z glTF) — к нижнему краю листа (+Y метки), начало — место сборки.
     */
    public static float[] markerFromModel(Marker mk, float scale, boolean onQr) {
        float[] m = new float[16];
        m[0] = scale;                // X glTF → X метки
        m[6] = -scale;               // Y glTF → −Z метки
        m[9] = scale;                // Z glTF → +Y метки
        m[13] = onQr ? 0 : mk.anchorMm / 1000f;
        m[15] = 1;
        return m;
    }

    // ---------- сглаживание ----------

    /**
     * Сглаживание позы: мелкое дрожание гасится сильно, заметное движение догоняется быстро;
     * одиночный скачок (ложное срабатывание) принимается, только если следующий кадр его подтвердил.
     */
    public static final class Filter {
        static final long RESET_NS = 600_000_000L;
        private float[] q, t, pendQ, pendT;
        private long lastNs;

        public void reset() {
            q = t = pendQ = pendT = null;
        }

        public float[] current() {
            return q == null ? null : compose(q, t);
        }

        public float[] update(float[] m, long ns) {
            float[] nq = quat(m), nt = {m[12], m[13], m[14]};
            if (q == null || ns - lastNs > RESET_NS) {
                q = nq;
                t = nt;
                pendQ = null;
                lastNs = ns;
                return current();
            }
            lastNs = ns;
            float dt = dist(t, nt), da = angle(q, nq);
            if (dt > 0.06f || da > 0.35f) {         // > 6 см или > 20°: ждём подтверждения
                if (pendQ != null && dist(pendT, nt) < 0.03f && angle(pendQ, nq) < 0.15f) {
                    q = nq;
                    t = nt;
                    pendQ = null;
                } else {
                    pendQ = nq;
                    pendT = nt;
                }
                return current();
            }
            pendQ = null;
            float k = dt < 0.004f && da < 0.03f ? 0.25f : dt < 0.015f && da < 0.08f ? 0.55f : 0.85f;
            q = nlerp(q, nq, k);
            for (int i = 0; i < 3; i++) t[i] += (nt[i] - t[i]) * k;
            return current();
        }
    }

    // ---------- алгебра ----------

    static double[] homography(double[] p, double[] q) {
        double[][] a = new double[8][9];
        for (int i = 0; i < 4; i++) {
            double x = p[2 * i], y = p[2 * i + 1], u = q[2 * i], v = q[2 * i + 1];
            a[2 * i] = new double[] {x, y, 1, 0, 0, 0, -u * x, -u * y, u};
            a[2 * i + 1] = new double[] {0, 0, 0, x, y, 1, -v * x, -v * y, v};
        }
        return gauss(a, 8);
    }

    /** Решение n×n системы (последний столбец — правая часть) с выбором главного элемента. */
    static double[] gauss(double[][] a, int n) {
        for (int c = 0; c < n; c++) {
            int piv = c;
            for (int r = c + 1; r < n; r++) if (Math.abs(a[r][c]) > Math.abs(a[piv][c])) piv = r;
            if (Math.abs(a[piv][c]) < 1e-12) return null;
            double[] tmp = a[c];
            a[c] = a[piv];
            a[piv] = tmp;
            for (int r = 0; r < n; r++) {
                if (r == c) continue;
                double f = a[r][c] / a[c][c];
                if (f == 0) continue;
                for (int k = c; k <= n; k++) a[r][k] -= f * a[c][k];
            }
        }
        double[] x = new double[n];
        for (int i = 0; i < n; i++) x[i] = a[i][n] / a[i][i];
        return x;
    }

    static double[] leastSquares(double[][] j, double[] r) {
        int m = j[0].length;
        double[][] a = new double[m][m + 1];
        for (int i = 0; i < m; i++) {
            for (int k = 0; k < m; k++) {
                double s = 0;
                for (int row = 0; row < j.length; row++) s += j[row][i] * j[row][k];
                a[i][k] = s + (i == k ? 1e-12 : 0);
            }
            double s = 0;
            for (int row = 0; row < j.length; row++) s += j[row][i] * r[row];
            a[i][m] = s;
        }
        return gauss(a, m);
    }

    static double[] residuals(double[][] r, double[] t, double[] p, double[] q, int n) {
        double[] res = new double[2 * n];
        for (int i = 0; i < n; i++) {
            double x = p[2 * i], y = p[2 * i + 1];
            double cx = r[0][0] * x + r[0][1] * y + t[0];
            double cy = r[1][0] * x + r[1][1] * y + t[1];
            double cz = r[2][0] * x + r[2][1] * y + t[2];
            res[2 * i] = cx / cz - q[2 * i];
            res[2 * i + 1] = cy / cz - q[2 * i + 1];
        }
        return res;
    }

    /** Ортонормированный базис, ближайший к столбцам a, b (симметрично относительно обоих). */
    static double[][] orthonormal(double[] a, double[] b) {
        double[] z = cross(a, b);
        if (norm(z) < 1e-12) return null;
        z = scale(z, 1 / norm(z));
        double[] pp = add(scale(a, 1 / norm(a)), scale(b, 1 / norm(b)));
        pp = scale(pp, 1 / norm(pp));
        double[] qq = cross(z, pp);
        double s = Math.sqrt(0.5);
        double[] x = scale(add(pp, scale(qq, -1)), s), y = scale(add(pp, qq), s);
        return new double[][] {{x[0], y[0], z[0]}, {x[1], y[1], z[1]}, {x[2], y[2], z[2]}};
    }

    static double[][] rodrigues(double[] w) {
        double th = norm(w);
        double[][] r = {{1, 0, 0}, {0, 1, 0}, {0, 0, 1}};
        if (th < 1e-15) return r;
        double x = w[0] / th, y = w[1] / th, z = w[2] / th, c = Math.cos(th), s = Math.sin(th), v = 1 - c;
        return new double[][] {
            {c + x * x * v, x * y * v - z * s, x * z * v + y * s},
            {y * x * v + z * s, c + y * y * v, y * z * v - x * s},
            {z * x * v - y * s, z * y * v + x * s, c + z * z * v},
        };
    }

    static double[][] mul(double[][] a, double[][] b) {
        double[][] r = new double[3][3];
        for (int i = 0; i < 3; i++) for (int k = 0; k < 3; k++) r[i][k] = a[i][0] * b[0][k] + a[i][1] * b[1][k] + a[i][2] * b[2][k];
        return r;
    }

    static double[] cross(double[] a, double[] b) {
        return new double[] {a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]};
    }

    static double norm(double[] a) {
        return Math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2]);
    }

    static double[] scale(double[] a, double s) {
        return new double[] {a[0] * s, a[1] * s, a[2] * s};
    }

    static double[] add(double[] a, double[] b) {
        return new double[] {a[0] + b[0], a[1] + b[1], a[2] + b[2]};
    }

    /** Кватернион (x, y, z, w) поворотной части матрицы 4×4. */
    public static float[] quat(float[] m) {
        float m00 = m[0], m11 = m[5], m22 = m[10], tr = m00 + m11 + m22;
        float x, y, z, w;
        if (tr > 0) {
            float s = (float) Math.sqrt(tr + 1) * 2;
            w = 0.25f * s;
            x = (m[6] - m[9]) / s;
            y = (m[8] - m[2]) / s;
            z = (m[1] - m[4]) / s;
        } else if (m00 > m11 && m00 > m22) {
            float s = (float) Math.sqrt(1 + m00 - m11 - m22) * 2;
            w = (m[6] - m[9]) / s;
            x = 0.25f * s;
            y = (m[4] + m[1]) / s;
            z = (m[8] + m[2]) / s;
        } else if (m11 > m22) {
            float s = (float) Math.sqrt(1 + m11 - m00 - m22) * 2;
            w = (m[8] - m[2]) / s;
            x = (m[4] + m[1]) / s;
            y = 0.25f * s;
            z = (m[9] + m[6]) / s;
        } else {
            float s = (float) Math.sqrt(1 + m22 - m00 - m11) * 2;
            w = (m[1] - m[4]) / s;
            x = (m[8] + m[2]) / s;
            y = (m[9] + m[6]) / s;
            z = 0.25f * s;
        }
        return normalizeQ(new float[] {x, y, z, w});
    }

    public static float[] compose(float[] q, float[] t) {
        float[] m = Mat4.fromTrs(t, q, new float[] {1, 1, 1});
        return m;
    }

    static float[] nlerp(float[] a, float[] b, float k) {
        float d = a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3], s = d < 0 ? -1 : 1;
        float[] r = new float[4];
        for (int i = 0; i < 4; i++) r[i] = a[i] + (s * b[i] - a[i]) * k;
        return normalizeQ(r);
    }

    static float[] normalizeQ(float[] q) {
        float n = (float) Math.sqrt(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3]);
        for (int i = 0; i < 4; i++) q[i] /= n;
        return q;
    }

    /** Угол между поворотами (радианы). */
    public static float angle(float[] a, float[] b) {
        float d = Math.abs(a[0] * b[0] + a[1] * b[1] + a[2] * b[2] + a[3] * b[3]);
        return 2 * (float) Math.acos(Math.min(1f, d));
    }

    static float dist(float[] a, float[] b) {
        float dx = a[0] - b[0], dy = a[1] - b[1], dz = a[2] - b[2];
        return (float) Math.sqrt(dx * dx + dy * dy + dz * dz);
    }
}

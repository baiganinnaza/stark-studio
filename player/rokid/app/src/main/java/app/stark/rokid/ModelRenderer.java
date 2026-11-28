package app.stark.rokid;

import android.opengl.GLES20;
import android.opengl.GLSurfaceView;
import android.opengl.Matrix;
import android.util.Log;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.FloatBuffer;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;

import javax.microedition.khronos.egl.EGLConfig;
import javax.microedition.khronos.opengles.GL10;

import app.stark.rokid.core.GlbModel;
import app.stark.rokid.core.Marker;
import app.stark.rokid.core.MarkerPose;

/**
 * 3D-схема шага на GLES 2.0. Фон чёрный: на волноводе очков чёрное прозрачно, видна только модель.
 * Готовые детали тусклые, детали шага голубые и «прилетают» по своему пути, крепёж оранжевый,
 * будущие детали скрыты.
 *
 * Два режима. «Перед глазами»: камера смотрит на всю сборку и слегка покачивается, чтобы был виден объём.
 * «На листе»: модель в натуральную величину стоит на листе с QR-меткой, поза листа приходит от
 * {@link PoseSource} (камера очков), проекция совпадает с полем зрения дисплея, так что модель
 * можно обойти и рассмотреть с любой стороны.
 */
final class ModelRenderer implements GLSurfaceView.Renderer {
    static final String TAG = "StarkRenderer";
    static final int HIDDEN = 0, DONE = 1, CURRENT = 2, FASTENER = 3, FULL = 4;
    static final float[] CYAN = {0.13f, 0.80f, 0.96f};
    static final float[] ORANGE = {1.0f, 0.55f, 0.12f};
    static final long MOVE_MS = 1300, CYCLE_MS = 2200;

    /** Неизменяемый снимок того, что рисовать; Activity подменяет его целиком. */
    static final class Frame {
        final GlbModel model;
        final Map<String, Integer> status;          // partId → HIDDEN..FULL
        final Map<String, float[][]> paths;         // partId → путь установки (смещения, последняя точка 0)
        final long animStart;

        Frame(GlbModel model, Map<String, Integer> status, Map<String, float[][]> paths, long animStart) {
            this.model = model;
            this.status = status;
            this.paths = paths != null ? paths : Collections.<String, float[][]>emptyMap();
            this.animStart = animStart;
        }
    }

    /** Откуда брать позу листа: «глаз ← метка» в метрах (OpenGL) или null, если лист не виден. */
    interface PoseSource {
        float[] eyeFromMarker();

        Marker marker();
    }

    /** Настройки режима «на листе»: поле зрения дисплея, калибровочный сдвиг, масштаб модели. */
    static final class Ar {
        final PoseSource source;
        final float fovDiag, offX, offY, scale;
        final boolean onQr, calibrating;

        Ar(PoseSource source, float fovDiag, float offX, float offY, float scale, boolean onQr, boolean calibrating) {
            this.source = source;
            this.fovDiag = fovDiag;
            this.offX = offX;
            this.offY = offY;
            this.scale = scale;
            this.onQr = onQr;
            this.calibrating = calibrating;
        }
    }

    private volatile Frame frame;
    private volatile Ar ar;
    /** Место сборки на дисплее в NDC (x, y; |x|,|y| ≤ 1 — на экране) и w (> 0 — перед глазами); null — лист не виден. */
    volatile float[] anchorNdc;
    /** Крест «место сборки» на дисплее в NDC (x, y, w) — для калибровки в одно касание; null — лист не виден. */
    volatile float[] crossNdc;
    private final float[] point = new float[4], clip = new float[4];
    private FloatBuffer reticle;
    private Marker outlineFor;
    private FloatBuffer outline;
    private int outlineQr, outlineAll;
    private volatile int insetTop, insetBottom;

    private int program, aPos, aNrm, uMVP, uModel, uColor, uLight, uFlat;
    private int width = 1, height = 1;
    private GlbModel uploaded;
    private final List<int[]> meshVbos = new ArrayList<>();     // по сеткам: id буферов примитивов
    private final List<int[]> meshCounts = new ArrayList<>();
    private final float[] proj = new float[16], view = new float[16], vp = new float[16], mvp = new float[16], model = new float[16], shift = new float[16];
    private final float[] base = new float[16], local = new float[16], tmp = new float[16], light = new float[3];

    void setFrame(Frame f) {
        frame = f;
    }

    /** null — режим «перед глазами», иначе модель на листе. */
    void setAr(Ar a) {
        ar = a;
    }

    /** Отступы 3D-области сверху и снизу (пиксели), чтобы модель не уходила под текст HUD. */
    void setInsets(int top, int bottom) {
        insetTop = top;
        insetBottom = bottom;
    }

    @Override
    public void onSurfaceCreated(GL10 gl, EGLConfig config) {
        program = link(VERTEX, FRAGMENT);
        aPos = GLES20.glGetAttribLocation(program, "aPos");
        aNrm = GLES20.glGetAttribLocation(program, "aNrm");
        uMVP = GLES20.glGetUniformLocation(program, "uMVP");
        uModel = GLES20.glGetUniformLocation(program, "uModel");
        uColor = GLES20.glGetUniformLocation(program, "uColor");
        uLight = GLES20.glGetUniformLocation(program, "uLight");
        uFlat = GLES20.glGetUniformLocation(program, "uFlat");
        uploaded = null;            // новый EGL-контекст: буферы надо загрузить заново
        meshVbos.clear();
        meshCounts.clear();
        GLES20.glClearColor(0f, 0f, 0f, 1f);
        GLES20.glEnable(GLES20.GL_DEPTH_TEST);
    }

    @Override
    public void onSurfaceChanged(GL10 gl, int w, int h) {
        width = Math.max(1, w);
        height = Math.max(1, h);
        reticle = null;
    }

    @Override
    public void onDrawFrame(GL10 gl) {
        GLES20.glViewport(0, 0, width, height);
        GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT | GLES20.GL_DEPTH_BUFFER_BIT);
        Frame f = frame;
        if (f == null || f.model == null || program == 0) return;
        if (f.model != uploaded) upload(f.model);

        long now = System.currentTimeMillis();
        Ar a = ar;
        if (a != null) {
            float[] eye = a.source.eyeFromMarker();
            Marker mk = a.source.marker();
            if (eye == null || mk == null) {            // лист не виден: HUD подсказывает, куда смотреть
                anchorNdc = null;
                crossNdc = null;
                return;
            }
            setupAr(a, eye, mk);
            Matrix.multiplyMM(mvp, 0, vp, 0, base, 0);
            float w = mvp[15];
            anchorNdc = new float[] {mvp[12] / w, mvp[13] / w, w};
            point[0] = 0;
            point[1] = mk.anchorMm / 1000f;
            point[2] = 0;
            point[3] = 1;
            Matrix.multiplyMV(clip, 0, vp, 0, point, 0);
            crossNdc = new float[] {clip[0] / clip[3], clip[1] / clip[3], clip[3]};
            GLES20.glUseProgram(program);
            GLES20.glUniform3f(uLight, 0.30f, 0.45f, -0.84f);     // «лампа» над листом (−Z метки — вверх)
            drawOutline(a, mk);
        } else {
            setupHeadLocked(f, now);
            GLES20.glUseProgram(program);
            GLES20.glUniform3f(uLight, light[0], light[1], light[2]);
        }

        GLES20.glUniform1f(uFlat, 0f);
        GLES20.glEnableVertexAttribArray(aPos);
        GLES20.glEnableVertexAttribArray(aNrm);

        long t = Math.max(0, now - f.animStart) % CYCLE_MS;
        float u = Math.min(1f, t / (float) MOVE_MS);
        float ease = 1 - (1 - u) * (1 - u) * (1 - u);
        float pulse = 0.82f + 0.18f * (float) Math.sin(now / 180.0);

        for (GlbModel.PartMesh pm : f.model.parts) {
            Integer st = f.status.get(pm.partId);
            int s = st != null ? st : HIDDEN;
            if (s == HIDDEN) continue;
            float[] off = (s == CURRENT || s == FASTENER) ? along(f.paths.get(pm.partId), ease) : null;
            Matrix.setIdentityM(shift, 0);
            if (off != null) Matrix.translateM(shift, 0, off[0], off[1], off[2]);
            Matrix.multiplyMM(local, 0, shift, 0, pm.world, 0);
            Matrix.multiplyMM(model, 0, base, 0, local, 0);
            Matrix.multiplyMM(mvp, 0, vp, 0, model, 0);
            GLES20.glUniformMatrix4fv(uMVP, 1, false, mvp, 0);
            GLES20.glUniformMatrix4fv(uModel, 1, false, model, 0);
            List<GlbModel.Primitive> prims = f.model.meshes.get(pm.mesh).primitives;
            int[] vbos = meshVbos.get(pm.mesh), counts = meshCounts.get(pm.mesh);
            for (int i = 0; i < prims.size(); i++) {
                float[] col = prims.get(i).color;
                if (s == CURRENT) GLES20.glUniform3f(uColor, CYAN[0] * pulse, CYAN[1] * pulse, CYAN[2] * pulse);
                else if (s == FASTENER) GLES20.glUniform3f(uColor, ORANGE[0] * pulse, ORANGE[1] * pulse, ORANGE[2] * pulse);
                else if (s == DONE) GLES20.glUniform3f(uColor, col[0] * 0.55f, col[1] * 0.55f, col[2] * 0.55f);
                else GLES20.glUniform3f(uColor, col[0], col[1], col[2]);
                GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, vbos[i]);
                GLES20.glVertexAttribPointer(aPos, 3, GLES20.GL_FLOAT, false, 24, 0);
                GLES20.glVertexAttribPointer(aNrm, 3, GLES20.GL_FLOAT, false, 24, 12);
                GLES20.glDrawArrays(GLES20.GL_TRIANGLES, 0, counts[i]);
            }
        }
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, 0);
    }

    /** «Перед глазами»: орбитальная камера вокруг сборки, viewport над текстом HUD. */
    private void setupHeadLocked(Frame f, long now) {
        int vh = Math.max(1, height - insetTop - insetBottom);
        GLES20.glViewport(0, insetBottom, width, vh);
        float[] c = f.model.center();
        float r = f.model.radius() * 1.25f;
        float fov = 34f;
        float aspect = (float) width / vh;
        float fit = (float) (r / Math.sin(Math.toRadians(fov / 2)));
        float dist = aspect < 1 ? fit / aspect : fit;
        double yaw = Math.toRadians(35 + 14 * Math.sin(now / 2600.0)), pitch = Math.toRadians(26);
        float ex = c[0] + (float) (dist * Math.cos(pitch) * Math.sin(yaw));
        float ey = c[1] + (float) (dist * Math.sin(pitch));
        float ez = c[2] + (float) (dist * Math.cos(pitch) * Math.cos(yaw));
        Matrix.perspectiveM(proj, 0, fov, aspect, dist / 20, dist * 4);
        Matrix.setLookAtM(view, 0, ex, ey, ez, c[0], c[1], c[2], 0, 1, 0);
        Matrix.multiplyMM(vp, 0, proj, 0, view, 0);

        Matrix.setIdentityM(base, 0);
        float lx = ex - c[0], ly = ey - c[1] + dist * 0.6f, lz = ez - c[2];
        float ll = (float) Math.sqrt(lx * lx + ly * ly + lz * lz);
        light[0] = lx / ll;
        light[1] = ly / ll;
        light[2] = lz / ll;
    }

    /**
     * «На листе»: viewport на весь дисплей, перспектива с полем зрения очков (по диагонали) и
     * калибровочным сдвигом в пикселях; вид = поза листа, модель = место сборки на листе.
     */
    private void setupAr(Ar a, float[] eye, Marker mk) {
        GLES20.glViewport(0, 0, width, height);
        double f = Math.hypot(width, height) / 2 / Math.tan(Math.toRadians(a.fovDiag / 2));
        float fovy = (float) Math.toDegrees(2 * Math.atan(height / 2.0 / f));
        Matrix.perspectiveM(tmp, 0, fovy, (float) width / height, 0.03f, 10f);
        Matrix.setIdentityM(shift, 0);
        shift[12] = 2 * a.offX / width;
        shift[13] = 2 * a.offY / height;
        Matrix.multiplyMM(proj, 0, shift, 0, tmp, 0);
        System.arraycopy(eye, 0, view, 0, 16);
        Matrix.multiplyMM(vp, 0, proj, 0, view, 0);
        System.arraycopy(MarkerPose.markerFromModel(mk, a.scale, a.onQr), 0, base, 0, 16);
    }

    /** Контур QR и крест места сборки; при калибровке ярко и с краем листа A4 — совместите с бумагой. */
    private void drawOutline(Ar a, Marker mk) {
        if (mk != outlineFor) buildOutline(mk);
        Matrix.multiplyMM(mvp, 0, vp, 0, IDENTITY, 0);
        GLES20.glUniformMatrix4fv(uMVP, 1, false, mvp, 0);
        GLES20.glUniformMatrix4fv(uModel, 1, false, IDENTITY, 0);
        GLES20.glUniform1f(uFlat, 1f);
        if (a.calibrating) GLES20.glUniform3f(uColor, 0.35f, 1f, 0.45f);
        else GLES20.glUniform3f(uColor, 0.22f, 0.32f, 0.26f);
        GLES20.glDisableVertexAttribArray(aNrm);
        GLES20.glVertexAttrib3f(aNrm, 0f, 0f, 1f);
        GLES20.glEnableVertexAttribArray(aPos);
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, 0);
        outline.position(0);
        GLES20.glVertexAttribPointer(aPos, 3, GLES20.GL_FLOAT, false, 12, outline);
        GLES20.glLineWidth(a.calibrating ? 3f : 2f);
        GLES20.glDrawArrays(GLES20.GL_LINES, 0, a.calibrating ? outlineAll : outlineQr);
        if (a.calibrating) {        // прицел «+» в центре дисплея: навести на крест листа и коснуться
            if (reticle == null) {
                float sx = 0.09f, sy = sx * width / height;
                float[] v = {-sx, 0, 0, sx, 0, 0, 0, -sy, 0, 0, sy, 0};
                reticle = ByteBuffer.allocateDirect(v.length * 4).order(ByteOrder.nativeOrder()).asFloatBuffer();
                reticle.put(v).rewind();
            }
            GLES20.glDisable(GLES20.GL_DEPTH_TEST);
            GLES20.glUniformMatrix4fv(uMVP, 1, false, IDENTITY, 0);
            GLES20.glUniform3f(uColor, 1f, 0.85f, 0.3f);
            reticle.position(0);
            GLES20.glVertexAttribPointer(aPos, 3, GLES20.GL_FLOAT, false, 12, reticle);
            GLES20.glDrawArrays(GLES20.GL_LINES, 0, 4);
            GLES20.glEnable(GLES20.GL_DEPTH_TEST);
        }
    }

    private void buildOutline(Marker mk) {
        List<float[]> segs = new ArrayList<>();
        float h = mk.sideMm / 2, ay = mk.anchorMm, k = 15;
        rect(segs, -h, -h, h, h);
        segs.add(new float[] {-k, ay, k, ay});
        segs.add(new float[] {0, ay - k, 0, ay + k});
        int qr = segs.size();
        if (mk.a4) rect(segs, -Marker.A4_W / 2, -Marker.A4_QR_TOP, Marker.A4_W / 2, Marker.A4_H - Marker.A4_QR_TOP);
        float[] v = new float[segs.size() * 6];
        for (int i = 0; i < segs.size(); i++) {
            float[] s = segs.get(i);
            float z = -0.0005f;         // на полмиллиметра над бумагой
            v[i * 6] = s[0] / 1000;
            v[i * 6 + 1] = s[1] / 1000;
            v[i * 6 + 2] = z;
            v[i * 6 + 3] = s[2] / 1000;
            v[i * 6 + 4] = s[3] / 1000;
            v[i * 6 + 5] = z;
        }
        outline = ByteBuffer.allocateDirect(v.length * 4).order(ByteOrder.nativeOrder()).asFloatBuffer();
        outline.put(v).rewind();
        outlineQr = qr * 2;
        outlineAll = segs.size() * 2;
        outlineFor = mk;
    }

    private static void rect(List<float[]> segs, float x0, float y0, float x1, float y1) {
        segs.add(new float[] {x0, y0, x1, y0});
        segs.add(new float[] {x1, y0, x1, y1});
        segs.add(new float[] {x1, y1, x0, y1});
        segs.add(new float[] {x0, y1, x0, y0});
    }

    private static final float[] IDENTITY = {1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1};

    /** Точка пути при прогрессе e (0 = начало пути, 1 = итоговая позиция), по длине отрезков. */
    static float[] along(float[][] path, float e) {
        if (path == null || path.length < 2) return null;
        float total = 0;
        float[] seg = new float[path.length - 1];
        for (int i = 0; i < seg.length; i++) {
            float dx = path[i + 1][0] - path[i][0], dy = path[i + 1][1] - path[i][1], dz = path[i + 1][2] - path[i][2];
            seg[i] = (float) Math.sqrt(dx * dx + dy * dy + dz * dz);
            total += seg[i];
        }
        if (total <= 0) return path[path.length - 1];
        float d = e * total;
        for (int i = 0; i < seg.length; i++) {
            if (d <= seg[i] || i == seg.length - 1) {
                float k = seg[i] > 0 ? Math.min(1f, d / seg[i]) : 1f;
                return new float[] {
                    path[i][0] + (path[i + 1][0] - path[i][0]) * k,
                    path[i][1] + (path[i + 1][1] - path[i][1]) * k,
                    path[i][2] + (path[i + 1][2] - path[i][2]) * k,
                };
            }
            d -= seg[i];
        }
        return path[path.length - 1];
    }

    private void upload(GlbModel m) {
        for (int[] ids : meshVbos) GLES20.glDeleteBuffers(ids.length, ids, 0);
        meshVbos.clear();
        meshCounts.clear();
        for (GlbModel.Mesh mesh : m.meshes) {
            int n = mesh.primitives.size();
            int[] ids = new int[n], counts = new int[n];
            if (n > 0) GLES20.glGenBuffers(n, ids, 0);
            for (int i = 0; i < n; i++) {
                GlbModel.Primitive p = mesh.primitives.get(i);
                FloatBuffer fb = ByteBuffer.allocateDirect(p.data.length * 4).order(ByteOrder.nativeOrder()).asFloatBuffer();
                fb.put(p.data);
                fb.rewind();
                GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, ids[i]);
                GLES20.glBufferData(GLES20.GL_ARRAY_BUFFER, p.data.length * 4, fb, GLES20.GL_STATIC_DRAW);
                counts[i] = p.vertexCount;
            }
            meshVbos.add(ids);
            meshCounts.add(counts);
        }
        GLES20.glBindBuffer(GLES20.GL_ARRAY_BUFFER, 0);
        uploaded = m;
    }

    private static int link(String vs, String fs) {
        int p = GLES20.glCreateProgram();
        GLES20.glAttachShader(p, compile(GLES20.GL_VERTEX_SHADER, vs));
        GLES20.glAttachShader(p, compile(GLES20.GL_FRAGMENT_SHADER, fs));
        GLES20.glLinkProgram(p);
        int[] ok = new int[1];
        GLES20.glGetProgramiv(p, GLES20.GL_LINK_STATUS, ok, 0);
        if (ok[0] == 0) {
            Log.e(TAG, "program: " + GLES20.glGetProgramInfoLog(p));
            return 0;
        }
        return p;
    }

    private static int compile(int type, String src) {
        int s = GLES20.glCreateShader(type);
        GLES20.glShaderSource(s, src);
        GLES20.glCompileShader(s);
        int[] ok = new int[1];
        GLES20.glGetShaderiv(s, GLES20.GL_COMPILE_STATUS, ok, 0);
        if (ok[0] == 0) Log.e(TAG, "shader: " + GLES20.glGetShaderInfoLog(s));
        return s;
    }

    static final String VERTEX =
            "uniform mat4 uMVP;\n"
            + "uniform mat4 uModel;\n"
            + "uniform vec3 uLight;\n"
            + "uniform float uFlat;\n"
            + "attribute vec3 aPos;\n"
            + "attribute vec3 aNrm;\n"
            + "varying float vShade;\n"
            + "void main() {\n"
            + "  gl_Position = uMVP * vec4(aPos, 1.0);\n"
            + "  vec3 n = normalize((uModel * vec4(aNrm, 0.0)).xyz);\n"
            + "  vShade = mix(0.38 + 0.62 * abs(dot(n, uLight)), 1.0, uFlat);\n"
            + "}\n";

    static final String FRAGMENT =
            "precision mediump float;\n"
            + "uniform vec3 uColor;\n"
            + "varying float vShade;\n"
            + "void main() { gl_FragColor = vec4(uColor * vShade, 1.0); }\n";
}

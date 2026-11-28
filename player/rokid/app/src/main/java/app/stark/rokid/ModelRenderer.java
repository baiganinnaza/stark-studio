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

/**
 * 3D-схема шага на GLES 2.0. Фон чёрный: на волноводе очков чёрное прозрачно, видна только модель.
 * Готовые детали тусклые, детали шага голубые и «прилетают» по своему пути, крепёж оранжевый,
 * будущие детали скрыты. Камера смотрит на всю сборку и слегка покачивается, чтобы был виден объём.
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

    private volatile Frame frame;
    private volatile int insetTop, insetBottom;

    private int program, aPos, aNrm, uMVP, uModel, uColor, uLight;
    private int width = 1, height = 1;
    private GlbModel uploaded;
    private final List<int[]> meshVbos = new ArrayList<>();     // по сеткам: id буферов примитивов
    private final List<int[]> meshCounts = new ArrayList<>();
    private final float[] proj = new float[16], view = new float[16], vp = new float[16], mvp = new float[16], model = new float[16], shift = new float[16];

    void setFrame(Frame f) {
        frame = f;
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
    }

    @Override
    public void onDrawFrame(GL10 gl) {
        GLES20.glViewport(0, 0, width, height);
        GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT | GLES20.GL_DEPTH_BUFFER_BIT);
        Frame f = frame;
        if (f == null || f.model == null || program == 0) return;
        if (f.model != uploaded) upload(f.model);

        int vh = Math.max(1, height - insetTop - insetBottom);
        GLES20.glViewport(0, insetBottom, width, vh);
        long now = System.currentTimeMillis();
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

        GLES20.glUseProgram(program);
        float lx = ex - c[0], ly = ey - c[1] + dist * 0.6f, lz = ez - c[2];
        float ll = (float) Math.sqrt(lx * lx + ly * ly + lz * lz);
        GLES20.glUniform3f(uLight, lx / ll, ly / ll, lz / ll);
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
            Matrix.multiplyMM(model, 0, shift, 0, pm.world, 0);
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
            + "attribute vec3 aPos;\n"
            + "attribute vec3 aNrm;\n"
            + "varying float vShade;\n"
            + "void main() {\n"
            + "  gl_Position = uMVP * vec4(aPos, 1.0);\n"
            + "  vec3 n = normalize((uModel * vec4(aNrm, 0.0)).xyz);\n"
            + "  vShade = 0.38 + 0.62 * abs(dot(n, uLight));\n"
            + "}\n";

    static final String FRAGMENT =
            "precision mediump float;\n"
            + "uniform vec3 uColor;\n"
            + "varying float vShade;\n"
            + "void main() { gl_FragColor = vec4(uColor * vShade, 1.0); }\n";
}

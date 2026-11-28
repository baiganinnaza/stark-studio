package app.stark.rokid.core;

import java.nio.Buffer;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Разбор model.glb из пакета .stark: узлы-детали (имя узла = partId) с мировой матрицей и сетки.
 *
 * Studio пишет сетки без нормалей и с индексами uint32, поэтому треугольники разворачиваются
 * в плоский массив (позиция + плоская нормаль): так модель рисуется на любом GLES 2.0 без
 * расширения OES_element_index_uint, а грани CAD-деталей выглядят чётко.
 */
public final class GlbModel {
    /** Не больше стольких треугольников во всей модели (Studio держит бюджет 200 тыс.). */
    public static final int MAX_TRIANGLES = 1_500_000;
    private static final int MAX_DEPTH = 64;

    /** Примитив сетки: 6 float на вершину (x, y, z, nx, ny, nz) в координатах сетки. */
    public static final class Primitive {
        public final float[] data;
        public final int vertexCount;
        public final float[] color;     // RGBA baseColorFactor

        Primitive(float[] data, float[] color) {
            this.data = data;
            this.vertexCount = data.length / 6;
            this.color = color;
        }
    }

    public static final class Mesh {
        public final List<Primitive> primitives = new ArrayList<>();
        final float[] min = {Float.MAX_VALUE, Float.MAX_VALUE, Float.MAX_VALUE};
        final float[] max = {-Float.MAX_VALUE, -Float.MAX_VALUE, -Float.MAX_VALUE};
    }

    /** Деталь: узел glTF с именем partId, сеткой и матрицей итоговой позиции в сцене. */
    public static final class PartMesh {
        public final String partId;
        public final int mesh;
        public final float[] world;

        PartMesh(String partId, int mesh, float[] world) {
            this.partId = partId;
            this.mesh = mesh;
            this.world = world;
        }
    }

    public final List<Mesh> meshes = new ArrayList<>();
    public final List<PartMesh> parts = new ArrayList<>();
    public final Map<String, float[][]> partBounds = new HashMap<>();   // partId → {min, max} в сцене
    public final float[] min = {Float.MAX_VALUE, Float.MAX_VALUE, Float.MAX_VALUE};
    public final float[] max = {-Float.MAX_VALUE, -Float.MAX_VALUE, -Float.MAX_VALUE};
    public int triangles;

    private GlbModel() {}

    public static GlbModel parse(byte[] glb) throws StarkFormatException {
        try {
            return new Parser(glb).run();
        } catch (JSONException e) {
            throw new StarkFormatException("model.glb: " + e.getMessage());
        } catch (IndexOutOfBoundsException | IllegalArgumentException e) {
            throw new StarkFormatException("model.glb повреждён: " + e.getMessage());
        }
    }

    public boolean hasPart(String id) {
        return partBounds.containsKey(id);
    }

    public float[] center() {
        return new float[] {(min[0] + max[0]) / 2, (min[1] + max[1]) / 2, (min[2] + max[2]) / 2};
    }

    public float radius() {
        float dx = max[0] - min[0], dy = max[1] - min[1], dz = max[2] - min[2];
        return Math.max(1e-3f, (float) Math.sqrt(dx * dx + dy * dy + dz * dz) / 2);
    }

    private static final class Parser {
        final ByteBuffer buf;
        JSONObject json;
        ByteBuffer bin;
        final GlbModel model = new GlbModel();

        Parser(byte[] glb) {
            buf = ByteBuffer.wrap(glb).order(ByteOrder.LITTLE_ENDIAN);
        }

        GlbModel run() throws StarkFormatException, JSONException {
            if (buf.capacity() < 20 || buf.getInt(0) != 0x46546C67) throw new StarkFormatException("model.glb: нет сигнатуры glTF");
            int length = Math.min(buf.getInt(8), buf.capacity());
            int off = 12;
            while (off + 8 <= length) {
                int chunkLen = buf.getInt(off);
                int type = buf.getInt(off + 4);
                if (chunkLen < 0 || off + 8 + chunkLen > length) throw new StarkFormatException("model.glb: обрезанный chunk");
                if (type == 0x4E4F534A) {           // JSON
                    byte[] b = new byte[chunkLen];
                    ByteBuffer d = buf.duplicate();
                    ((Buffer) d).position(off + 8);
                    d.get(b);
                    json = new JSONObject(new String(b, StandardCharsets.UTF_8).trim());
                } else if (type == 0x004E4942) {    // BIN
                    ByteBuffer d = buf.duplicate();
                    ((Buffer) d).limit(off + 8 + chunkLen);
                    ((Buffer) d).position(off + 8);
                    bin = d.slice().order(ByteOrder.LITTLE_ENDIAN);
                }
                off += 8 + ((chunkLen + 3) & ~3);
            }
            if (json == null) throw new StarkFormatException("model.glb: нет JSON");
            JSONArray buffers = json.optJSONArray("buffers");
            if (buffers != null && buffers.length() > 0 && buffers.getJSONObject(0).has("uri"))
                throw new StarkFormatException("model.glb: внешние буферы не поддерживаются");

            JSONArray meshes = json.optJSONArray("meshes");
            for (int i = 0; meshes != null && i < meshes.length(); i++) model.meshes.add(readMesh(meshes.getJSONObject(i)));

            JSONArray nodes = json.optJSONArray("nodes");
            if (nodes == null) nodes = new JSONArray();
            JSONArray roots;
            JSONArray scenes = json.optJSONArray("scenes");
            if (scenes != null && scenes.length() > 0) {
                roots = scenes.getJSONObject(json.optInt("scene", 0)).optJSONArray("nodes");
            } else {
                roots = new JSONArray();
                for (int i = 0; i < nodes.length(); i++) roots.put(i);
            }
            for (int i = 0; roots != null && i < roots.length(); i++) walk(nodes, roots.getInt(i), Mat4.identity(), 0);
            return model;
        }

        void walk(JSONArray nodes, int idx, float[] parent, int depth) throws StarkFormatException, JSONException {
            if (depth > MAX_DEPTH) throw new StarkFormatException("model.glb: слишком глубокое дерево узлов");
            JSONObject n = nodes.getJSONObject(idx);
            float[] world = Mat4.mul(parent, local(n));
            String name = n.optString("name", "");
            if (n.has("mesh") && !name.isEmpty()) {
                int mi = n.getInt("mesh");
                Mesh mesh = model.meshes.get(mi);
                model.parts.add(new PartMesh(name, mi, world));
                float[][] b = transformBox(world, mesh.min, mesh.max);
                float[][] prev = model.partBounds.get(name);
                if (prev != null) b = union(prev, b);
                model.partBounds.put(name, b);
                for (int k = 0; k < 3; k++) {
                    model.min[k] = Math.min(model.min[k], b[0][k]);
                    model.max[k] = Math.max(model.max[k], b[1][k]);
                }
            }
            JSONArray ch = n.optJSONArray("children");
            for (int i = 0; ch != null && i < ch.length(); i++) walk(nodes, ch.getInt(i), world, depth + 1);
        }

        static float[] local(JSONObject n) throws JSONException {
            JSONArray m = n.optJSONArray("matrix");
            if (m != null && m.length() == 16) {
                float[] r = new float[16];
                for (int i = 0; i < 16; i++) r[i] = (float) m.getDouble(i);
                return r;
            }
            return Mat4.fromTrs(floats(n.optJSONArray("translation"), new float[] {0, 0, 0}),
                    floats(n.optJSONArray("rotation"), new float[] {0, 0, 0, 1}),
                    floats(n.optJSONArray("scale"), new float[] {1, 1, 1}));
        }

        static float[] floats(JSONArray a, float[] def) throws JSONException {
            if (a == null || a.length() != def.length) return def;
            float[] r = new float[def.length];
            for (int i = 0; i < r.length; i++) r[i] = (float) a.getDouble(i);
            return r;
        }

        Mesh readMesh(JSONObject m) throws StarkFormatException, JSONException {
            Mesh mesh = new Mesh();
            JSONArray prims = m.getJSONArray("primitives");
            for (int p = 0; p < prims.length(); p++) {
                JSONObject pr = prims.getJSONObject(p);
                if (pr.optInt("mode", 4) != 4) continue;    // только треугольники
                int posAcc = pr.getJSONObject("attributes").getInt("POSITION");
                float[] pos = readVec3(posAcc);
                int[] idx = pr.has("indices") ? readIndices(pr.getInt("indices")) : null;
                int nIdx = idx != null ? idx.length : pos.length / 3;
                int tris = nIdx / 3;
                model.triangles += tris;
                if (model.triangles > MAX_TRIANGLES)
                    throw new StarkFormatException("model.glb: слишком много треугольников (> " + MAX_TRIANGLES + ")");
                float[] out = new float[tris * 18];
                for (int t = 0; t < tris; t++) {
                    int a = idx != null ? idx[t * 3] : t * 3, b = idx != null ? idx[t * 3 + 1] : t * 3 + 1, c = idx != null ? idx[t * 3 + 2] : t * 3 + 2;
                    if (Math.max(a, Math.max(b, c)) * 3 + 2 >= pos.length || Math.min(a, Math.min(b, c)) < 0)
                        throw new StarkFormatException("model.glb: индекс вне массива вершин");
                    float ux = pos[b * 3] - pos[a * 3], uy = pos[b * 3 + 1] - pos[a * 3 + 1], uz = pos[b * 3 + 2] - pos[a * 3 + 2];
                    float vx = pos[c * 3] - pos[a * 3], vy = pos[c * 3 + 1] - pos[a * 3 + 1], vz = pos[c * 3 + 2] - pos[a * 3 + 2];
                    float nx = uy * vz - uz * vy, ny = uz * vx - ux * vz, nz = ux * vy - uy * vx;
                    float len = (float) Math.sqrt(nx * nx + ny * ny + nz * nz);
                    if (len > 0) {
                        nx /= len;
                        ny /= len;
                        nz /= len;
                    }
                    int[] vs = {a, b, c};
                    for (int k = 0; k < 3; k++) {
                        int o = t * 18 + k * 6, v = vs[k] * 3;
                        out[o] = pos[v];
                        out[o + 1] = pos[v + 1];
                        out[o + 2] = pos[v + 2];
                        out[o + 3] = nx;
                        out[o + 4] = ny;
                        out[o + 5] = nz;
                    }
                }
                for (int v = 0; v < pos.length; v += 3) {
                    for (int k = 0; k < 3; k++) {
                        mesh.min[k] = Math.min(mesh.min[k], pos[v + k]);
                        mesh.max[k] = Math.max(mesh.max[k], pos[v + k]);
                    }
                }
                mesh.primitives.add(new Primitive(out, materialColor(pr.optInt("material", -1))));
            }
            return mesh;
        }

        float[] materialColor(int mi) throws JSONException {
            JSONArray mats = json.optJSONArray("materials");
            if (mi < 0 || mats == null || mi >= mats.length()) return new float[] {0.7f, 0.7f, 0.72f, 1f};
            JSONObject pbr = mats.getJSONObject(mi).optJSONObject("pbrMetallicRoughness");
            return floats(pbr != null ? pbr.optJSONArray("baseColorFactor") : null, new float[] {0.7f, 0.7f, 0.72f, 1f});
        }

        /** Окно данных accessor'а: (буфер, начало, шаг между элементами). */
        ByteBuffer view(JSONObject acc, int elemSize, int[] strideOut) throws StarkFormatException, JSONException {
            if (bin == null) throw new StarkFormatException("model.glb: нет бинарного буфера");
            if (!acc.has("bufferView")) throw new StarkFormatException("model.glb: accessor без bufferView");
            JSONObject bv = json.getJSONArray("bufferViews").getJSONObject(acc.getInt("bufferView"));
            int start = bv.optInt("byteOffset", 0) + acc.optInt("byteOffset", 0);
            int stride = bv.optInt("byteStride", 0);
            if (stride == 0) stride = elemSize;
            int count = acc.getInt("count");
            long end = (long) start + (long) stride * (count - 1) + elemSize;
            if (count > 0 && (start < 0 || end > bv.optInt("byteOffset", 0) + bv.getInt("byteLength") || end > bin.capacity()))
                throw new StarkFormatException("model.glb: accessor за пределами буфера");
            strideOut[0] = stride;
            ByteBuffer d = bin.duplicate().order(ByteOrder.LITTLE_ENDIAN);
            ((Buffer) d).position(start);
            return d;
        }

        float[] readVec3(int ai) throws StarkFormatException, JSONException {
            JSONObject acc = json.getJSONArray("accessors").getJSONObject(ai);
            if (acc.getInt("componentType") != 5126 || !"VEC3".equals(acc.getString("type")))
                throw new StarkFormatException("model.glb: POSITION должен быть float VEC3");
            int count = acc.getInt("count");
            int[] stride = new int[1];
            ByteBuffer d = view(acc, 12, stride);
            int base = d.position();
            float[] r = new float[count * 3];
            for (int i = 0; i < count; i++) {
                int o = base + i * stride[0];
                r[i * 3] = d.getFloat(o);
                r[i * 3 + 1] = d.getFloat(o + 4);
                r[i * 3 + 2] = d.getFloat(o + 8);
            }
            return r;
        }

        int[] readIndices(int ai) throws StarkFormatException, JSONException {
            JSONObject acc = json.getJSONArray("accessors").getJSONObject(ai);
            int ct = acc.getInt("componentType");
            int size = ct == 5125 ? 4 : ct == 5123 ? 2 : ct == 5121 ? 1 : -1;
            if (size < 0) throw new StarkFormatException("model.glb: неизвестный тип индексов " + ct);
            int count = acc.getInt("count");
            int[] stride = new int[1];
            ByteBuffer d = view(acc, size, stride);
            int base = d.position();
            int[] r = new int[count];
            for (int i = 0; i < count; i++) {
                int o = base + i * stride[0];
                r[i] = size == 4 ? d.getInt(o) : size == 2 ? (d.getShort(o) & 0xFFFF) : (d.get(o) & 0xFF);
            }
            return r;
        }
    }

    static float[][] transformBox(float[] m, float[] mn, float[] mx) {
        float[] lo = {Float.MAX_VALUE, Float.MAX_VALUE, Float.MAX_VALUE};
        float[] hi = {-Float.MAX_VALUE, -Float.MAX_VALUE, -Float.MAX_VALUE};
        if (mn[0] > mx[0]) return new float[][] {new float[3], new float[3]};    // пустая сетка
        for (int i = 0; i < 8; i++) {
            float[] p = Mat4.apply(m, (i & 1) == 0 ? mn[0] : mx[0], (i & 2) == 0 ? mn[1] : mx[1], (i & 4) == 0 ? mn[2] : mx[2]);
            for (int k = 0; k < 3; k++) {
                lo[k] = Math.min(lo[k], p[k]);
                hi[k] = Math.max(hi[k], p[k]);
            }
        }
        return new float[][] {lo, hi};
    }

    static float[][] union(float[][] a, float[][] b) {
        float[][] r = new float[2][3];
        for (int k = 0; k < 3; k++) {
            r[0][k] = Math.min(a[0][k], b[0][k]);
            r[1][k] = Math.max(a[1][k], b[1][k]);
        }
        return r;
    }
}

package app.stark.rokid.core;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Пакет .stark v1 (spec/stark-format-v1.md): manifest.json, steps.json, model.glb, hints/*.json. */
public final class StarkPackage {
    public static final int FORMAT_VERSION = 1;
    static final long MAX_ENTRY = 96L << 20;
    static final long MAX_TOTAL = 160L << 20;

    public static final class Part {
        public String id, name;
        public int qty;
        public boolean fastener;
    }

    public static final class Fastener {
        public final List<String> partIds = new ArrayList<>();
        public String name;
        public int qty;
        public Double torqueNm;                 // null, если момент не задан
        public final Map<String, float[][]> partPaths = new HashMap<>();
    }

    public static final class Step {
        public String id, title, tool, hintKey, review;
        public final List<String> parts = new ArrayList<>();
        public final List<Fastener> fasteners = new ArrayList<>();
        public float[][] insertPath;
        public final Map<String, float[][]> partPaths = new HashMap<>();
        public final List<String> checks = new ArrayList<>();
    }

    public String productId, productName, sha256;
    public final List<String> languages = new ArrayList<>();
    public final Map<String, Part> parts = new LinkedHashMap<>();
    public final List<Step> steps = new ArrayList<>();
    public final Map<String, Map<String, String>> hints = new HashMap<>();
    public GlbModel model;

    private StarkPackage() {}

    public static StarkPackage read(byte[] zip, String sha256) throws StarkFormatException {
        Map<String, byte[]> files = unzip(zip);
        StarkPackage p = new StarkPackage();
        p.sha256 = sha256;
        try {
            p.readManifest(json(files, "manifest.json"));
            p.readSteps(json(files, "steps.json"));
            for (Map.Entry<String, byte[]> e : files.entrySet()) {
                String n = e.getKey();
                if (n.startsWith("hints/") && n.endsWith(".json") && n.indexOf('/', 6) < 0) {
                    JSONObject h = new JSONObject(new String(e.getValue(), StandardCharsets.UTF_8));
                    Map<String, String> m = new HashMap<>();
                    for (Iterator<String> it = h.keys(); it.hasNext(); ) {
                        String k = it.next();
                        if (!h.isNull(k)) m.put(k, h.optString(k));
                    }
                    p.hints.put(n.substring(6, n.length() - 5), m);
                }
            }
        } catch (JSONException e) {
            throw new StarkFormatException("Ошибка JSON в пакете: " + e.getMessage());
        }
        byte[] glb = files.get("model.glb");
        if (glb == null) throw new StarkFormatException("В пакете нет model.glb");
        p.model = GlbModel.parse(glb);
        p.check();
        return p;
    }

    static Map<String, byte[]> unzip(byte[] zip) throws StarkFormatException {
        if (zip.length == 0) throw new StarkFormatException("Пустой файл пакета");
        Map<String, byte[]> out = new HashMap<>();
        long total = 0;
        try (ZipInputStream z = new ZipInputStream(new ByteArrayInputStream(zip), StandardCharsets.UTF_8)) {
            byte[] buf = new byte[1 << 16];
            for (ZipEntry e; (e = z.getNextEntry()) != null; ) {
                if (e.isDirectory()) continue;
                ByteArrayOutputStream b = new ByteArrayOutputStream();
                for (int n; (n = z.read(buf)) > 0; ) {
                    b.write(buf, 0, n);
                    total += n;
                    if (b.size() > MAX_ENTRY || total > MAX_TOTAL)
                        throw new StarkFormatException("Слишком большой файл в пакете: " + e.getName());
                }
                out.put(e.getName(), b.toByteArray());
            }
        } catch (IOException e) {
            throw new StarkFormatException("Файл не является пакетом .stark (не zip)");
        }
        if (out.isEmpty()) throw new StarkFormatException("Файл не является пакетом .stark (не zip)");
        return out;
    }

    static JSONObject json(Map<String, byte[]> files, String name) throws StarkFormatException, JSONException {
        byte[] b = files.get(name);
        if (b == null) throw new StarkFormatException("В пакете нет " + name);
        return new JSONObject(new String(b, StandardCharsets.UTF_8));
    }

    void readManifest(JSONObject m) throws StarkFormatException {
        int v = m.optInt("formatVersion", -1);
        if (v != FORMAT_VERSION)
            throw new StarkFormatException("Версия формата " + v + " не поддерживается (плеер понимает v" + FORMAT_VERSION + "). Обновите Stark для Rokid.");
        if (!"Y".equals(m.optString("upAxis", "Y"))) throw new StarkFormatException("Ось вверх '" + m.optString("upAxis") + "', ожидалась Y");
        if (!"m".equals(m.optString("units", "m"))) throw new StarkFormatException("Единицы модели '" + m.optString("units") + "', ожидались метры");
        productId = str(m, "productId");
        productName = str(m, "productName");
        JSONArray l = m.optJSONArray("languages");
        for (int i = 0; l != null && i < l.length(); i++) languages.add(l.optString(i));
    }

    void readSteps(JSONObject s) throws StarkFormatException, JSONException {
        JSONArray ps = s.optJSONArray("parts");
        for (int i = 0; ps != null && i < ps.length(); i++) {
            JSONObject o = ps.getJSONObject(i);
            Part p = new Part();
            p.id = str(o, "id");
            if (p.id.isEmpty()) throw new StarkFormatException("Деталь без id");
            p.name = str(o, "name");
            p.qty = o.optInt("qty", 1);
            JSONArray tags = o.optJSONArray("tags");
            for (int k = 0; tags != null && k < tags.length(); k++) p.fastener |= "fastener".equals(tags.optString(k));
            parts.put(p.id, p);
        }
        JSONArray ss = s.optJSONArray("steps");
        for (int i = 0; ss != null && i < ss.length(); i++) {
            JSONObject o = ss.getJSONObject(i);
            Step st = new Step();
            st.id = str(o, "id");
            st.title = str(o, "title");
            st.tool = str(o, "tool");
            st.hintKey = str(o, "hintKey");
            st.review = o.isNull("review") ? null : o.optString("review");
            strings(o.optJSONArray("parts"), st.parts);
            strings(o.optJSONArray("checks"), st.checks);
            st.insertPath = path(o.opt("insertPath"));
            paths(o.optJSONObject("partPaths"), st.partPaths);
            JSONArray fs = o.optJSONArray("fasteners");
            for (int k = 0; fs != null && k < fs.length(); k++) {
                JSONObject f = fs.getJSONObject(k);
                Fastener fa = new Fastener();
                strings(f.optJSONArray("partIds"), fa.partIds);
                fa.name = str(f, "name");
                fa.qty = f.optInt("qty", fa.partIds.size());
                fa.torqueNm = f.isNull("torqueNm") || !f.has("torqueNm") ? null : f.optDouble("torqueNm");
                paths(f.optJSONObject("partPaths"), fa.partPaths);
                st.fasteners.add(fa);
            }
            steps.add(st);
        }
        if (steps.isEmpty()) throw new StarkFormatException("В пакете нет ни одного шага");
    }

    /** Контракт формата: каждая деталь шага известна, есть в model.glb и встречается ровно в одном шаге. */
    void check() throws StarkFormatException {
        Set<String> seen = new HashSet<>();
        for (Step st : steps) {
            if (st.parts.isEmpty() && st.fasteners.isEmpty()) throw new StarkFormatException("Шаг " + st.id + " без деталей");
            for (String id : stepParts(st)) {
                if (!parts.containsKey(id)) throw new StarkFormatException("Шаг " + st.id + ": неизвестная деталь " + id);
                if (!model.hasPart(id)) throw new StarkFormatException("В model.glb нет детали " + id);
                if (!seen.add(id)) throw new StarkFormatException("Деталь " + id + " встречается в нескольких шагах");
            }
        }
    }

    public static List<String> stepParts(Step st) {
        List<String> r = new ArrayList<>(st.parts);
        for (Fastener f : st.fasteners) r.addAll(f.partIds);
        return r;
    }

    /** Путь установки детали в шаге: partPaths шага, partPaths крепежа или insertPath первой детали. */
    public static float[][] pathOf(Step st, String partId) {
        float[][] p = st.partPaths.get(partId);
        if (p != null) return p;
        for (Fastener f : st.fasteners) {
            p = f.partPaths.get(partId);
            if (p != null) return p;
        }
        if (!st.parts.isEmpty() && st.parts.get(0).equals(partId)) return st.insertPath;
        return null;
    }

    /** Подсказка на языке lang, иначе ru, иначе заголовок шага. */
    public String hint(Step st, String lang) {
        for (String l : new String[] {lang, "ru"}) {
            Map<String, String> h = hints.get(l);
            String t = h != null ? h.get(st.hintKey) : null;
            if (t != null && !t.trim().isEmpty()) return t.trim();
        }
        return st.title;
    }

    /** Языки, на которых в пакете есть подсказки (ru первым). */
    public List<String> hintLanguages() {
        List<String> r = new ArrayList<>();
        for (String l : new String[] {"ru", "kk", "en"}) {
            Map<String, String> h = hints.get(l);
            if (h != null && !h.isEmpty()) r.add(l);
        }
        if (r.isEmpty()) r.add("ru");
        return Collections.unmodifiableList(r);
    }

    static String str(JSONObject o, String k) {
        return o.isNull(k) ? "" : o.optString(k, "");
    }

    static void strings(JSONArray a, List<String> out) {
        for (int i = 0; a != null && i < a.length(); i++) if (!a.isNull(i)) out.add(a.optString(i));
    }

    static void paths(JSONObject o, Map<String, float[][]> out) throws JSONException {
        if (o == null) return;
        for (Iterator<String> it = o.keys(); it.hasNext(); ) {
            String k = it.next();
            float[][] p = path(o.opt(k));
            if (p != null) out.put(k, p);
        }
    }

    static float[][] path(Object v) throws JSONException {
        if (!(v instanceof JSONArray)) return null;
        JSONArray a = (JSONArray) v;
        if (a.length() < 2) return null;
        float[][] r = new float[a.length()][3];
        for (int i = 0; i < a.length(); i++) {
            JSONArray p = a.getJSONArray(i);
            for (int k = 0; k < 3; k++) r[i][k] = (float) p.getDouble(k);
        }
        return r;
    }
}

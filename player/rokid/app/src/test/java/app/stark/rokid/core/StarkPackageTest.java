package app.stark.rokid.core;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.fail;

import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.zip.ZipEntry;
import java.util.zip.ZipInputStream;
import java.util.zip.ZipOutputStream;
import java.io.ByteArrayInputStream;

import org.junit.Test;

/** Пакет из samples/ (тот же, что кладётся в assets) читается так, как его пишет Studio. */
public class StarkPackageTest {
    static byte[] sample() throws Exception {
        return Files.readAllBytes(Paths.get(System.getProperty("stark.sample")));
    }

    @Test
    public void readsStudioSample() throws Exception {
        StarkPackage p = StarkPackage.read(sample(), "x");
        assertEquals("Редукторный модуль", p.productName);
        assertEquals(17, p.parts.size());
        assertEquals(8, p.steps.size());
        assertEquals(17, p.model.parts.size());
        assertEquals(7656, p.model.triangles);
        int vertices = 0;
        for (GlbModel.Mesh m : p.model.meshes) for (GlbModel.Primitive pr : m.primitives) vertices += pr.vertexCount;
        assertTrue(vertices > 0);
        // сборка стоит на y = 0 (метры, Y вверх), размеры порядка десятков сантиметров
        assertEquals(0f, p.model.min[1], 1e-4f);
        assertTrue(p.model.radius() > 0.03f && p.model.radius() < 1f);
        StarkPackage.Step first = p.steps.get(0);
        assertEquals("Основание", p.parts.get(first.parts.get(0)).name.split(":")[0]);
        assertTrue(p.hint(first, "kk").length() > 0);                 // нет kk → ru
        StarkPackage.Step cover = null;
        for (StarkPackage.Step s : p.steps) if (!s.fasteners.isEmpty() && s.fasteners.get(0).name.contains("M6")) cover = s;
        assertNotNull(cover);
        assertEquals(4, cover.fasteners.get(0).qty);
        assertTrue(StepText.details(cover).contains("×4"));
        float[][] path = StarkPackage.pathOf(cover, cover.parts.get(0));
        assertNotNull(path);
        assertEquals(0f, path[path.length - 1][1], 0f);               // последняя точка пути = итоговая позиция
        assertTrue(path[0][1] > 0.03f);                                // крышка приходит сверху (≥ 40 мм)
    }

    @Test
    public void rejectsNewerFormatAndBrokenZip() throws Exception {
        byte[] newer = rewrite(sample(), "manifest.json", "\"formatVersion\": 1", "\"formatVersion\": 2");
        try {
            StarkPackage.read(newer, "x");
            fail();
        } catch (StarkFormatException e) {
            assertTrue(e.getMessage().contains("Обновите Stark"));
        }
        try {
            StarkPackage.read("not a zip".getBytes(StandardCharsets.UTF_8), "x");
            fail();
        } catch (StarkFormatException e) {
            assertTrue(e.getMessage().contains("не zip"));
        }
    }

    @Test
    public void touchGestures() {
        TouchGesture g = new TouchGesture();
        g.down(100, 100, 0);
        assertEquals(TouchGesture.Action.NEXT, g.up(300, 110, 100, 50));
        g.down(300, 100, 0);
        assertEquals(TouchGesture.Action.PREV, g.up(100, 100, 100, 50));
        g.down(100, 100, 0);
        assertEquals(TouchGesture.Action.TAP, g.up(105, 102, 100, 50));
        g.down(100, 100, 0);
        assertEquals(TouchGesture.Action.LONG, g.up(100, 100, 900, 50));
        assertEquals("1 шаг 3 шага 5 шагов 11 шагов 22 шага", StepText.steps(1) + " " + StepText.steps(3) + " " + StepText.steps(5) + " " + StepText.steps(11) + " " + StepText.steps(22));
    }

    static byte[] rewrite(byte[] zip, String name, String from, String to) throws Exception {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        try (ZipInputStream in = new ZipInputStream(new ByteArrayInputStream(zip)); ZipOutputStream z = new ZipOutputStream(out)) {
            for (ZipEntry e; (e = in.getNextEntry()) != null; ) {
                byte[] b = in.readAllBytes();
                if (e.getName().equals(name)) b = new String(b, StandardCharsets.UTF_8).replace(from, to).getBytes(StandardCharsets.UTF_8);
                z.putNextEntry(new ZipEntry(e.getName()));
                z.write(b);
                z.closeEntry();
            }
        }
        return out.toByteArray();
    }
}

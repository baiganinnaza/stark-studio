package app.stark.rokid.core;

import com.google.zxing.EncodeHintType;
import com.google.zxing.qrcode.decoder.ErrorCorrectionLevel;
import com.google.zxing.qrcode.encoder.ByteMatrix;
import com.google.zxing.qrcode.encoder.Encoder;

import java.util.EnumMap;
import java.util.Map;
import java.util.Locale;

/**
 * Лист A4 с QR-меткой Stark ({@link Marker#DEFAULT_TEXT}) в SVG, размеры в миллиметрах.
 * Генерируется тестом в app/build/marker/, build.sh переводит его в PDF (rsvg-convert).
 */
final class MarkerSheet {
    private MarkerSheet() {}

    /** Матрица QR: версия 2 (25 модулей, есть выравнивающий узор), коррекция H — код читается, даже если его частично закрыть. */
    static ByteMatrix matrix(String text) throws Exception {
        Map<EncodeHintType, Object> hints = new EnumMap<>(EncodeHintType.class);
        hints.put(EncodeHintType.QR_VERSION, 2);
        return Encoder.encode(text, ErrorCorrectionLevel.H, hints).getMatrix();
    }

    static String svg(String text) throws Exception {
        Marker mk = Marker.parse(text);
        ByteMatrix m = matrix(text);
        int n = m.getWidth();
        float side = mk.sideMm, mod = side / n;
        float cx = Marker.A4_W / 2, cy = Marker.A4_QR_TOP, x0 = cx - side / 2, y0 = cy - side / 2;
        float ay = cy + mk.anchorMm;
        StringBuilder s = new StringBuilder();
        s.append("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n");
        s.append("<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"210mm\" height=\"297mm\" viewBox=\"0 0 210 297\""
                + " font-family=\"DejaVu Sans, Arial, sans-serif\">\n");
        s.append("<rect width=\"210\" height=\"297\" fill=\"#fff\"/>\n");
        s.append("<g fill=\"#000\" shape-rendering=\"crispEdges\">\n");
        for (int y = 0; y < n; y++) {
            for (int x = 0; x < n; ) {
                if (m.get(x, y) != 1) {
                    x++;
                    continue;
                }
                int run = 1;
                while (x + run < n && m.get(x + run, y) == 1) run++;
                s.append(String.format(Locale.ROOT, "<rect x=\"%.3f\" y=\"%.3f\" width=\"%.3f\" height=\"%.3f\"/>\n",
                        x0 + x * mod, y0 + y * mod, run * mod + 0.01f, mod + 0.01f));
                x += run;
            }
        }
        s.append("</g>\n");
        // подписи
        s.append(String.format(Locale.ROOT, "<text x=\"105\" y=\"%.1f\" font-size=\"4.2\" text-anchor=\"middle\" fill=\"#444\">"
                + "↑ QR-код — дальше от себя · Stark · метка для очков Rokid</text>\n", y0 + side + 23));   // ниже «тихой зоны» QR (4 модуля)
        // место сборки
        s.append(String.format(Locale.ROOT, "<circle cx=\"105\" cy=\"%.1f\" r=\"35\" fill=\"none\" stroke=\"#999\" stroke-width=\"0.5\" stroke-dasharray=\"3 2\"/>\n", ay));
        s.append(String.format(Locale.ROOT, "<path d=\"M90 %.1f H120 M105 %.1f V%.1f\" stroke=\"#000\" stroke-width=\"0.8\"/>\n", ay, ay - 15, ay + 15));
        s.append(String.format(Locale.ROOT, "<text x=\"105\" y=\"%.1f\" font-size=\"4\" text-anchor=\"middle\" fill=\"#666\">место сборки</text>\n", ay + 28));
        // линейка для проверки масштаба печати
        float ry = 284;
        s.append(String.format(Locale.ROOT, "<path d=\"M55 %.1f H155\" stroke=\"#000\" stroke-width=\"0.4\"/>\n", ry));
        for (int i = 0; i <= 10; i++)
            s.append(String.format(Locale.ROOT, "<path d=\"M%.1f %.1f V%.1f\" stroke=\"#000\" stroke-width=\"0.3\"/>\n",
                    55f + i * 10, ry - (i % 5 == 0 ? 3 : 1.6f), ry));
        s.append(String.format(Locale.ROOT, "<text x=\"105\" y=\"%.1f\" font-size=\"3.4\" text-anchor=\"middle\" fill=\"#444\">"
                + "100 мм · печатать в масштабе 100%% · сторона QR-кода %.0f мм — проверьте линейкой</text>\n", ry + 6, side));
        s.append(String.format(Locale.ROOT, "<text x=\"105\" y=\"%.1f\" font-size=\"3.4\" text-anchor=\"middle\" fill=\"#444\">"
                + "Лист лежит на столе ровно; QR не сгибать и не закрывать</text>\n", ry - 7));
        s.append("</svg>\n");
        return s.toString();
    }
}

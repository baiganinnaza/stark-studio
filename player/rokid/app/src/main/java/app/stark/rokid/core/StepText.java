package app.stark.rokid.core;

import java.util.Locale;

/** Тексты HUD для шага: короткие строки под маленький экран очков. */
public final class StepText {
    private StepText() {}

    public static String header(int index, int count) {
        return "Шаг " + (index + 1) + " из " + count;
    }

    /** Инструмент и крепёж одной строкой: «Шестигранник 5 мм · Болт M6 ×4, 9.5 Н·м». */
    public static String details(StarkPackage.Step st) {
        StringBuilder b = new StringBuilder();
        if (st.tool != null && !st.tool.isEmpty()) b.append(st.tool);
        for (StarkPackage.Fastener f : st.fasteners) {
            if (b.length() > 0) b.append("  ·  ");
            b.append(f.name.isEmpty() ? "Крепёж" : f.name).append(" ×").append(f.qty);
            if (f.torqueNm != null) b.append(", ").append(String.format(Locale.ROOT, "%.1f", f.torqueNm)).append(" Н·м");
        }
        return b.toString();
    }

    public static String review(StarkPackage.Step st) {
        return st.review == null || st.review.isEmpty() ? "" : "! Проверить: " + st.review;
    }

    public static String checks(StarkPackage.Step st) {
        StringBuilder b = new StringBuilder();
        for (String c : st.checks) b.append(b.length() > 0 ? "\n" : "").append("□ ").append(c);
        return b.toString();
    }

    public static String steps(int n) {
        int m10 = n % 10, m100 = n % 100;
        String w = m10 == 1 && m100 != 11 ? "шаг" : m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14) ? "шага" : "шагов";
        return n + " " + w;
    }
}

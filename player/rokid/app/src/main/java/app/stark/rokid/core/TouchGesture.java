package app.stark.rokid.core;

/** Жест по касанию экрана (телефон, Rokid Station, эмулятор): свайп, касание, долгое касание. */
public final class TouchGesture {
    public enum Action { NONE, NEXT, PREV, TAP, LONG }

    static final long LONG_MS = 650;

    private float x0, y0;
    private long t0;
    private boolean down;

    public void down(float x, float y, long t) {
        x0 = x;
        y0 = y;
        t0 = t;
        down = true;
    }

    /** minSwipe: порог свайпа в пикселях; вперёд = вправо или вниз. */
    public Action up(float x, float y, long t, float minSwipe) {
        if (!down) return Action.NONE;
        down = false;
        float dx = x - x0, dy = y - y0;
        float ax = Math.abs(dx), ay = Math.abs(dy);
        if (Math.max(ax, ay) >= minSwipe) {
            float d = ax >= ay ? dx : dy;
            return d > 0 ? Action.NEXT : Action.PREV;
        }
        return t - t0 >= LONG_MS ? Action.LONG : Action.TAP;
    }
}

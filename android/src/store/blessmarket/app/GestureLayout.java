package store.blessmarket.app;

import android.animation.ValueAnimator;
import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.RectF;
import android.view.HapticFeedbackConstants;
import android.view.MotionEvent;
import android.view.ViewConfiguration;
import android.view.animation.DecelerateInterpolator;
import android.webkit.WebView;
import android.widget.FrameLayout;

/**
 * Holds the WebView and adds two phone gestures that a plain WebView lacks:
 *  - pull down at the top of a page to reload it (spinner drops in from the top);
 *  - swipe in from the left or right edge to go back (arrow bubble follows the finger),
 *    for phones with neither navigation buttons nor the system back gesture.
 * Where the system back gesture is on, Android takes edge swipes itself and this stays out of the way.
 */
public class GestureLayout extends FrameLayout {

    public interface Listener {
        /** Reload the page; call {@link #setRefreshing(boolean)} with false when it has loaded. */
        void onRefresh();
        /** Go back a page (or leave the app on the first page). */
        void onBack();
        /** True while a full-screen view (e.g. the offline page) covers the web page. */
        boolean coverShowing();
    }

    private static final int BRAND = Color.parseColor("#C2185B");
    private static final int NONE = 0, PULLING = 1, SWIPING = 2;

    private final WebView web;
    private final Listener listener;
    private final int slop;
    private final float density;

    private int mode = NONE;
    private boolean pullCandidate, edgeLeft, edgeRight;
    private Boolean pullAllowed; // null while the page is being asked
    private int pullQuery;       // ignores answers to older questions
    private float downX, downY, startX, startY;
    private boolean armed;       // past the trigger point (for the haptic tick)

    private float pullOffset;    // px the spinner has dropped
    private boolean refreshing;
    private float spin;          // spinner rotation while refreshing
    private float swipeOffset;   // px the back bubble has come in
    private boolean swipeFromLeft = true;
    private float swipeY;
    private ValueAnimator anim;

    private final Paint circle = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint shadow = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint stroke = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final RectF arcBox = new RectF();
    private final Path path = new Path();

    private final Runnable spinner = new Runnable() {
        @Override public void run() {
            if (!refreshing) return;
            spin = (spin + 9) % 360;
            invalidate();
            postOnAnimation(this);
        }
    };
    private final Runnable giveUp = () -> setRefreshing(false);

    public GestureLayout(Context context, WebView web, Listener listener) {
        super(context);
        this.web = web;
        this.listener = listener;
        this.slop = ViewConfiguration.get(context).getScaledTouchSlop();
        this.density = context.getResources().getDisplayMetrics().density;
        setWillNotDraw(false);
        circle.setColor(Color.WHITE);
        shadow.setColor(Color.argb(40, 0, 0, 0));
        stroke.setStyle(Paint.Style.STROKE);
        stroke.setStrokeCap(Paint.Cap.ROUND);
        stroke.setStrokeJoin(Paint.Join.ROUND);
        stroke.setStrokeWidth(dp(3));
    }

    private float dp(float v) { return v * density; }
    private float radius() { return dp(20); }
    private float pullTrigger() { return dp(72); }
    private float pullMax() { return dp(120); }
    private float pullRest() { return dp(64); }
    private float swipeTrigger() { return dp(64); }
    private float swipeMax() { return dp(88); }

    // --- touch -------------------------------------------------------------------------------

    @Override
    public boolean dispatchTouchEvent(MotionEvent ev) {
        float x = ev.getX(), y = ev.getY();
        switch (ev.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                mode = NONE;
                armed = false;
                downX = x;
                downY = y;
                float edge = dp(24);
                edgeLeft = x <= getPaddingLeft() + edge;
                edgeRight = x >= getWidth() - getPaddingRight() - edge;
                pullCandidate = !refreshing && y >= web.getTop() && !web.canScrollVertically(-1)
                        && web.getScrollY() == 0;
                if (pullCandidate) askPage(x - web.getLeft(), y - web.getTop());
                break;

            case MotionEvent.ACTION_POINTER_DOWN:
                if (mode == NONE) { pullCandidate = false; edgeLeft = edgeRight = false; }
                break;

            case MotionEvent.ACTION_MOVE:
                if (mode == PULLING) { dragPull(y); return true; }
                if (mode == SWIPING) { dragSwipe(x, y); return true; }
                float dx = x - downX, dy = y - downY;
                if ((edgeLeft && dx > slop || edgeRight && dx < -slop) && Math.abs(dx) > Math.abs(dy) * 1.5f) {
                    cancelChildren(ev);
                    mode = SWIPING;
                    swipeFromLeft = edgeLeft;
                    startX = x;
                    stopAnim();
                    dragSwipe(x, y);
                    return true;
                }
                if (Math.abs(dy) > slop * 3) { edgeLeft = edgeRight = false; }
                if (pullCandidate) {
                    if (dy < -slop || Math.abs(dx) > Math.abs(dy) && Math.abs(dx) > slop
                            || Boolean.FALSE.equals(pullAllowed) || web.getScrollY() != 0) {
                        pullCandidate = false;
                    } else if (dy > slop && Boolean.TRUE.equals(pullAllowed)) {
                        cancelChildren(ev);
                        mode = PULLING;
                        startY = y;
                        stopAnim();
                        dragPull(y);
                        return true;
                    }
                }
                break;

            case MotionEvent.ACTION_UP:
            case MotionEvent.ACTION_CANCEL:
                boolean up = ev.getActionMasked() == MotionEvent.ACTION_UP;
                if (mode == PULLING) {
                    mode = NONE;
                    if (up && pullOffset >= pullTrigger()) {
                        setRefreshing(true);
                        animatePull(pullRest());
                        listener.onRefresh();
                    } else {
                        animatePull(0);
                    }
                    return true;
                }
                if (mode == SWIPING) {
                    mode = NONE;
                    if (up && swipeOffset >= swipeTrigger()) listener.onBack();
                    animateSwipe();
                    return true;
                }
                pullCandidate = false;
                break;
        }
        return super.dispatchTouchEvent(ev);
    }

    /** Tell the web page the touch is ours from now on. */
    private void cancelChildren(MotionEvent ev) {
        MotionEvent c = MotionEvent.obtain(ev);
        c.setAction(MotionEvent.ACTION_CANCEL);
        super.dispatchTouchEvent(c);
        c.recycle();
    }

    /**
     * Ask the page whether a pull here should reload: not when the finger is in a panel that is
     * scrolled down (chat, menu drawer), inside a large pop-up, or while the page locks scrolling.
     */
    private void askPage(float vx, float vy) {
        if (listener.coverShowing()) { pullAllowed = true; return; }
        pullAllowed = null;
        final int query = ++pullQuery;
        String js = "(function(x,y,w){try{var s=innerWidth/w,d=document,se=d.scrollingElement||d.documentElement;"
                + "if(se.scrollTop>0)return 0;"
                + "if(getComputedStyle(d.body).overflowY=='hidden'||getComputedStyle(d.documentElement).overflowY=='hidden')return 0;"
                + "for(var el=d.elementFromPoint(x*s,y*s);el&&el!==d.body&&el!==d.documentElement;el=el.parentElement){"
                + "var st=getComputedStyle(el);"
                + "if(el.scrollTop>0&&/(auto|scroll)/.test(st.overflowY))return 0;"
                + "if(st.position=='fixed'&&el.offsetHeight>innerHeight*0.4)return 0;}"
                + "return 1;}catch(e){return 1;}})(" + vx + "," + vy + "," + Math.max(1, web.getWidth()) + ")";
        web.evaluateJavascript(js, value -> {
            if (query == pullQuery) pullAllowed = "1".equals(value);
        });
    }

    private void dragPull(float y) {
        float raw = Math.max(0, y - startY + slop);
        float off = Math.min(pullMax(), raw * 0.55f);
        pullOffset = off;
        tick(off >= pullTrigger());
        invalidate();
    }

    private void dragSwipe(float x, float y) {
        float raw = Math.abs(x - startX) + slop;
        swipeOffset = Math.min(swipeMax(), raw * 0.6f);
        swipeY = Math.max(getPaddingTop() + radius() * 2, Math.min(getHeight() - getPaddingBottom() - radius() * 2, y));
        tick(swipeOffset >= swipeTrigger());
        invalidate();
    }

    private void tick(boolean past) {
        if (past && !armed) performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY);
        armed = past;
    }

    // --- refreshing state --------------------------------------------------------------------

    public boolean isRefreshing() { return refreshing; }

    public void setRefreshing(boolean on) {
        if (on == refreshing) return;
        refreshing = on;
        removeCallbacks(giveUp);
        if (on) {
            postOnAnimation(spinner);
            postDelayed(giveUp, 20000); // never spin forever
        } else {
            animatePull(0);
        }
    }

    private void stopAnim() {
        if (anim != null) { anim.cancel(); anim = null; }
    }

    private void animatePull(float to) {
        stopAnim();
        anim = ValueAnimator.ofFloat(pullOffset, to);
        anim.setDuration(220);
        anim.setInterpolator(new DecelerateInterpolator());
        anim.addUpdateListener(a -> { pullOffset = (float) a.getAnimatedValue(); invalidate(); });
        anim.start();
    }

    private void animateSwipe() {
        stopAnim();
        anim = ValueAnimator.ofFloat(swipeOffset, 0);
        anim.setDuration(180);
        anim.setInterpolator(new DecelerateInterpolator());
        anim.addUpdateListener(a -> { swipeOffset = (float) a.getAnimatedValue(); invalidate(); });
        anim.start();
    }

    // --- drawing -----------------------------------------------------------------------------

    @Override
    protected void dispatchDraw(Canvas canvas) {
        super.dispatchDraw(canvas);
        if (pullOffset > 0.5f) drawPull(canvas);
        if (swipeOffset > 0.5f) drawSwipe(canvas);
    }

    private void drawBubble(Canvas c, float cx, float cy, float r, int fill) {
        c.drawCircle(cx, cy + dp(1.5f), r + dp(1.5f), shadow);
        circle.setColor(fill);
        c.drawCircle(cx, cy, r, circle);
    }

    private void drawPull(Canvas c) {
        float r = radius();
        float cx = web.getLeft() + web.getWidth() / 2f;
        float cy = web.getTop() - r + pullOffset;
        drawBubble(c, cx, cy, r, Color.WHITE);

        float progress = Math.min(1f, pullOffset / pullTrigger());
        float ar = r * 0.52f;
        arcBox.set(cx - ar, cy - ar, cx + ar, cy + ar);
        stroke.setColor(BRAND);
        stroke.setAlpha(refreshing ? 255 : (int) (110 + 145 * progress));
        if (refreshing) {
            c.drawArc(arcBox, spin, 270, false, stroke);
            return;
        }
        float start = -90 + progress * 200, sweep = 30 + 270 * progress;
        c.drawArc(arcBox, start, sweep, false, stroke);
        // arrow head at the end of the arc
        double end = Math.toRadians(start + sweep);
        float ex = cx + (float) (ar * Math.cos(end)), ey = cy + (float) (ar * Math.sin(end));
        float tx = (float) -Math.sin(end), ty = (float) Math.cos(end); // tangent (direction of travel)
        float nx = (float) Math.cos(end), ny = (float) Math.sin(end);  // outward
        float h = dp(4.5f);
        path.reset();
        path.moveTo(ex + tx * h, ey + ty * h);
        path.lineTo(ex + nx * h - tx * h * 0.3f, ey + ny * h - ty * h * 0.3f);
        path.moveTo(ex + tx * h, ey + ty * h);
        path.lineTo(ex - nx * h - tx * h * 0.3f, ey - ny * h - ty * h * 0.3f);
        c.drawPath(path, stroke);
    }

    private void drawSwipe(Canvas c) {
        float r = radius() * 1.1f;
        boolean ready = swipeOffset >= swipeTrigger();
        float edgeX = swipeFromLeft ? getPaddingLeft() : getWidth() - getPaddingRight();
        float cx = swipeFromLeft ? edgeX - r + swipeOffset : edgeX + r - swipeOffset;
        drawBubble(c, cx, swipeY, r, ready ? BRAND : Color.WHITE);

        stroke.setColor(ready ? Color.WHITE : BRAND);
        stroke.setAlpha(255);
        float w = r * 0.32f, hgt = r * 0.45f;
        // a "<" back chevron, whichever edge it came from
        path.reset();
        path.moveTo(cx + w * 0.6f, swipeY - hgt);
        path.lineTo(cx - w * 0.6f, swipeY);
        path.lineTo(cx + w * 0.6f, swipeY + hgt);
        c.drawPath(path, stroke);
    }

    @Override
    protected void onDetachedFromWindow() {
        removeCallbacks(spinner);
        removeCallbacks(giveUp);
        stopAnim();
        super.onDetachedFromWindow();
    }
}

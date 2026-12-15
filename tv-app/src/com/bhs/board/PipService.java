package com.bhs.board;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.provider.Settings;
import android.util.DisplayMetrics;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.View;
import android.view.WindowManager;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;

/**
 * The floating window: a small, movable, resizable picture over whatever the TV shows, including
 * the PS5 on HDMI. Brian builds in Minecraft with the PS5 controller and uses the TV remote here.
 *
 * Remote, while the window is up:
 *   arrows / OK  go to what is in the window (next row of the build, next picture)
 *   hold OK      changes what the arrows do: Use -> Move -> Size -> See-through -> Use
 *                (see-through, Brian 15 Dec: left/right = fainter/more solid, 20% to 100%)
 *   Back         in Move or Size: back to Use. In Use: hides the window.
 * Where it sits and how big it is are remembered.
 *
 * Needs "display over other apps" (the installer grants it with adb: appops SYSTEM_ALERT_WINDOW allow).
 */
public class PipService extends Service {
    static final String EXTRA_URL = "url";
    private static final int MODE_USE = 0, MODE_MOVE = 1, MODE_SIZE = 2, MODE_SEE = 3, MODES = 4;
    private static final String[] MODE_NAME = { "Arrows: the window's content", "Arrows: move", "Arrows: size",
            "Arrows: see-through (left fainter, right more solid)" };
    private static final float MIN_ALPHA = 0.2f;
    private static final long HOLD_MS = 700;

    private WindowManager wm;
    private FrameLayout root;
    private WebView web;
    private TextView label;
    private WindowManager.LayoutParams lp;
    private int mode = MODE_USE;
    private boolean holdFired;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final Runnable hideLabel = new Runnable() { @Override public void run() { if (label != null) label.setVisibility(View.GONE); } };

    static boolean canDraw(Context c) {
        return Build.VERSION.SDK_INT < 23 || Settings.canDrawOverlays(c);
    }

    @Override public IBinder onBind(Intent i) { return null; }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        goForeground();
        String url = intent == null ? null : intent.getStringExtra(EXTRA_URL);
        if ("stop".equals(url)) { stopSelf(); return START_NOT_STICKY; }
        if (!canDraw(this)) { stopSelf(); return START_NOT_STICKY; }
        if (root == null) build();
        if (url != null) web.loadUrl(url);
        root.requestFocus();
        flash(MODE_NAME[mode] + "  ·  hold OK to move, size or see through  ·  Back hides");
        return START_STICKY;
    }

    private void goForeground() {
        String ch = "pip";
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationManager nm = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
            nm.createNotificationChannel(new NotificationChannel(ch, "Floating window", NotificationManager.IMPORTANCE_LOW));
        }
        Notification.Builder b = Build.VERSION.SDK_INT >= 26 ? new Notification.Builder(this, ch) : new Notification.Builder(this);
        b.setContentTitle("BHS Board window").setSmallIcon(android.R.drawable.ic_menu_gallery);
        startForeground(41, b.build());
    }

    private SharedPreferences prefs() { return getSharedPreferences("pip", MODE_PRIVATE); }

    private void build() {
        wm = (WindowManager) getSystemService(WINDOW_SERVICE);
        DisplayMetrics dm = getResources().getDisplayMetrics();
        int sw = dm.widthPixels, sh = dm.heightPixels;
        root = new FrameLayout(this) {
            @Override public boolean dispatchKeyEvent(KeyEvent e) { return onKey(e) || super.dispatchKeyEvent(e); }
        };
        root.setFocusable(true);
        root.setFocusableInTouchMode(true);
        GradientDrawable frame = new GradientDrawable();
        frame.setColor(0xFF121417);
        frame.setStroke(Math.max(2, sw / 480), 0xFFE3A23B);
        frame.setCornerRadius(sw / 120f);
        root.setBackground(frame);
        int pad = Math.max(2, sw / 480);
        root.setPadding(pad, pad, pad, pad);

        web = Web.make(this, "pip");
        web.setWebViewClient(new WebViewClient());
        web.setFocusable(false);           // keys come through root.onKey, then into the page
        root.addView(web, new FrameLayout.LayoutParams(-1, -1));

        label = new TextView(this);
        label.setTextColor(Color.WHITE);
        label.setTextSize(13);
        label.setBackgroundColor(0xCC000000);
        label.setPadding(sw / 120, sw / 240, sw / 120, sw / 240);
        FrameLayout.LayoutParams llp = new FrameLayout.LayoutParams(-2, -2, Gravity.BOTTOM | Gravity.CENTER_HORIZONTAL);
        root.addView(label, llp);

        int type = Build.VERSION.SDK_INT >= 26 ? WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
                : WindowManager.LayoutParams.TYPE_PHONE;
        SharedPreferences p = prefs();
        lp = new WindowManager.LayoutParams(
                p.getInt("w", sw * 3 / 10), p.getInt("h", sh * 3 / 10), type,
                WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS, PixelFormat.TRANSLUCENT);
        lp.gravity = Gravity.TOP | Gravity.LEFT;
        lp.alpha = Math.max(MIN_ALPHA, Math.min(1f, p.getFloat("a", 1f)));
        lp.x = p.getInt("x", sw - lp.width - sw / 30);
        lp.y = p.getInt("y", sh / 20);
        clamp();
        wm.addView(root, lp);
    }

    private void clamp() {
        DisplayMetrics dm = getResources().getDisplayMetrics();
        int sw = dm.widthPixels, sh = dm.heightPixels;
        lp.width = Math.max(sw / 8, Math.min(sw, lp.width));
        lp.height = Math.max(sh / 8, Math.min(sh, lp.height));
        lp.x = Math.max(0, Math.min(sw - lp.width, lp.x));
        lp.y = Math.max(0, Math.min(sh - lp.height, lp.y));
    }

    private void save() {
        prefs().edit().putInt("x", lp.x).putInt("y", lp.y).putInt("w", lp.width).putInt("h", lp.height)
                .putFloat("a", lp.alpha).apply();
    }

    private void flash(String text) {
        label.setText(text);
        label.setVisibility(View.VISIBLE);
        ui.removeCallbacks(hideLabel);
        if (mode == MODE_USE) ui.postDelayed(hideLabel, 3500);
    }

    private boolean onKey(KeyEvent e) {
        int code = e.getKeyCode();
        boolean down = e.getAction() == KeyEvent.ACTION_DOWN, up = e.getAction() == KeyEvent.ACTION_UP;
        boolean ok = code == KeyEvent.KEYCODE_DPAD_CENTER || code == KeyEvent.KEYCODE_ENTER;
        if (ok) {
            if (down && e.getRepeatCount() == 0) holdFired = false;
            if (down && !holdFired && e.getEventTime() - e.getDownTime() >= HOLD_MS) {
                holdFired = true;
                mode = (mode + 1) % MODES;
                flash(MODE_NAME[mode] + (mode == MODE_SEE ? "  ·  now " + Math.round(lp.alpha * 100) + "%" : "")
                        + (mode == MODE_USE ? "" : "  ·  Back when done"));
            } else if (up && !holdFired && mode == MODE_USE) {
                sendToPage(KeyEvent.KEYCODE_ENTER);
            }
            return true;
        }
        if (code == KeyEvent.KEYCODE_BACK) {
            if (up) {
                if (mode != MODE_USE) { mode = MODE_USE; save(); flash(MODE_NAME[mode]); }
                else stopSelf();
            }
            return true;
        }
        boolean arrow = code == KeyEvent.KEYCODE_DPAD_LEFT || code == KeyEvent.KEYCODE_DPAD_RIGHT
                || code == KeyEvent.KEYCODE_DPAD_UP || code == KeyEvent.KEYCODE_DPAD_DOWN;
        if (!arrow) return false;           // volume, input, home: the TV's own
        if (!down) return true;
        if (mode == MODE_USE) { sendToPage(code); return true; }
        if (mode == MODE_SEE) {
            float d = (code == KeyEvent.KEYCODE_DPAD_RIGHT || code == KeyEvent.KEYCODE_DPAD_UP) ? 0.1f : -0.1f;
            lp.alpha = Math.max(MIN_ALPHA, Math.min(1f, Math.round((lp.alpha + d) * 10) / 10f));
            wm.updateViewLayout(root, lp);
            save();
            flash(MODE_NAME[mode] + "  ·  " + Math.round(lp.alpha * 100) + "%  ·  Back when done");
            return true;
        }
        DisplayMetrics dm = getResources().getDisplayMetrics();
        int step = Math.max(8, dm.widthPixels / (e.getRepeatCount() > 3 ? 25 : 60));
        int dx = code == KeyEvent.KEYCODE_DPAD_LEFT ? -step : code == KeyEvent.KEYCODE_DPAD_RIGHT ? step : 0;
        int dy = code == KeyEvent.KEYCODE_DPAD_UP ? -step : code == KeyEvent.KEYCODE_DPAD_DOWN ? step : 0;
        if (mode == MODE_MOVE) { lp.x += dx; lp.y += dy; }
        else { lp.width += dx; lp.height += dy; }
        clamp();
        wm.updateViewLayout(root, lp);
        save();
        return true;
    }

    /** Arrows and OK, as keyboard keys in the page (the Tacoma planner's TV mode and the picture viewer read them). */
    private void sendToPage(int code) {
        String key = code == KeyEvent.KEYCODE_DPAD_LEFT ? "ArrowLeft" : code == KeyEvent.KEYCODE_DPAD_RIGHT ? "ArrowRight"
                : code == KeyEvent.KEYCODE_DPAD_UP ? "ArrowUp" : code == KeyEvent.KEYCODE_DPAD_DOWN ? "ArrowDown" : "Enter";
        web.evaluateJavascript("document.dispatchEvent(new KeyboardEvent('keydown',{key:'" + key + "',bubbles:true}))", null);
    }

    @Override
    public void onDestroy() {
        ui.removeCallbacksAndMessages(null);
        if (root != null) {
            try { wm.removeView(root); } catch (Exception ignored) { }
            web.destroy();
            root = null;
        }
        super.onDestroy();
    }
}

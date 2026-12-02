package com.bhs.board;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.content.Intent;
import android.graphics.Bitmap;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.view.KeyEvent;
import android.view.WindowManager;
import android.webkit.CookieManager;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;

/**
 * BHS Board for Android TV: Brian's Action Board (things to do, things to buy) full screen.
 *
 * A window onto the live /tv page, so every change to the board reaches the TV with no new app.
 * The remote's arrows and OK reach the page as ordinary keys; Back goes to the page (it closes the
 * "Heading out" list); hold Back, or press the menu key, for Reload / Change address / Close.
 * The screen stays on while it is open, and a lost connection retries by itself.
 */
public class MainActivity extends Activity {
    private static final long MENU_HOLD_MS = 1000;
    private static final long RETRY_MS = 6000;
    private static final long REFRESH_ON_RETURN_MS = 5 * 60 * 1000;

    private WebView web;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private String versionName = "?";
    private boolean offline;
    private boolean menuShownThisPress;
    private long pausedAt;

    private final Runnable retry = new Runnable() {
        @Override public void run() { if (offline) load(); }
    };

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        try { versionName = getPackageManager().getPackageInfo(getPackageName(), 0).versionName; } catch (Exception ignored) { }
        rememberUrlFrom(getIntent());
        web = Web.make(this, versionName);
        web.setWebViewClient(new Client());
        setContentView(web);
        load();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (rememberUrlFrom(intent)) load();
    }

    /** `adb shell am start -n com.bhs.board/.MainActivity --es url <address>` sets the address. */
    private boolean rememberUrlFrom(Intent intent) {
        String u = intent == null ? null : intent.getStringExtra("url");
        if (u == null || u.trim().isEmpty()) return false;
        Web.prefs(this).edit().putString("url", u.trim()).apply();
        return true;
    }

    private void load() {
        ui.removeCallbacks(retry);
        offline = false;
        web.loadUrl(Web.url(this));
    }

    private void showOffline(String why) {
        if (offline) return;
        offline = true;
        web.loadDataWithBaseURL(null, Web.offlinePage(why, Web.url(this)), "text/html", "utf-8", null);
        ui.removeCallbacks(retry);
        ui.postDelayed(retry, RETRY_MS);
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        int code = e.getKeyCode();
        boolean down = e.getAction() == KeyEvent.ACTION_DOWN;
        boolean up = e.getAction() == KeyEvent.ACTION_UP;
        if (code == KeyEvent.KEYCODE_MENU) { if (up) showMenu(); return true; }
        if (code == KeyEvent.KEYCODE_BACK || code == KeyEvent.KEYCODE_BUTTON_B) {
            if (down) {
                if (e.getRepeatCount() == 0) menuShownThisPress = false;
                else if (!menuShownThisPress && e.getEventTime() - e.getDownTime() >= MENU_HOLD_MS) {
                    menuShownThisPress = true;
                    showMenu();
                }
            } else if (up && !menuShownThisPress && !e.isCanceled()) {
                if (offline) moveTaskToBack(true);
                else web.evaluateJavascript("window.BoardTV?(BoardTV.back(),1):0", null);
            }
            return true;
        }
        if (offline && up && (code == KeyEvent.KEYCODE_DPAD_CENTER || code == KeyEvent.KEYCODE_ENTER)) {
            load();
            return true;
        }
        return super.dispatchKeyEvent(e);
    }

    private void showMenu() {
        String[] items = { "Reload", "Change the board address…", "Close BHS Board" };
        new AlertDialog.Builder(this)
                .setTitle("BHS Board " + versionName)
                .setItems(items, new DialogInterface.OnClickListener() {
                    @Override public void onClick(DialogInterface dialog, int which) {
                        if (which == 0) load();
                        else if (which == 1) askAddress();
                        else finish();
                    }
                })
                .show();
    }

    private void askAddress() {
        final EditText box = new EditText(this);
        box.setSingleLine();
        box.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        box.setText(Web.url(this));
        new AlertDialog.Builder(this)
                .setTitle("Board address")
                .setMessage("Normally " + Web.DEFAULT_URL)
                .setView(box)
                .setPositiveButton("Open", new DialogInterface.OnClickListener() {
                    @Override public void onClick(DialogInterface d, int w) {
                        String u = box.getText().toString().trim();
                        if (u.isEmpty()) u = Web.DEFAULT_URL;
                        if (!u.matches("(?i)^https?://.*")) u = "https://" + u;
                        Web.prefs(MainActivity.this).edit().putString("url", u).apply();
                        load();
                    }
                })
                .setNeutralButton("Normal address", new DialogInterface.OnClickListener() {
                    @Override public void onClick(DialogInterface d, int w) {
                        Web.prefs(MainActivity.this).edit().remove("url").apply();
                        load();
                    }
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    @Override protected void onResume() {
        super.onResume();
        web.onResume();
        // Back after a while away: show what is true now, not what was on screen when it was left.
        if (pausedAt > 0 && System.currentTimeMillis() - pausedAt > REFRESH_ON_RETURN_MS) load();
    }

    @Override protected void onPause() {
        pausedAt = System.currentTimeMillis();
        web.onPause();
        CookieManager.getInstance().flush();
        super.onPause();
    }

    @Override protected void onDestroy() {
        ui.removeCallbacksAndMessages(null);
        web.destroy();
        super.onDestroy();
    }

    final class Client extends WebViewClient {
        @Override public boolean shouldOverrideUrlLoading(WebView v, String u) { return false; }
        @Override public void onPageStarted(WebView v, String u, Bitmap icon) { }
        @Override public void onPageFinished(WebView v, String u) { CookieManager.getInstance().flush(); }

        @Override public void onReceivedError(WebView v, WebResourceRequest req, WebResourceError err) {
            if (req.isForMainFrame()) showOffline(String.valueOf(err.getDescription()));
        }

        @SuppressWarnings("deprecation")
        @Override public void onReceivedError(WebView v, int code, String desc, String failingUrl) {
            if (Build.VERSION.SDK_INT < 23) showOffline(desc);
        }

        @Override public void onReceivedHttpError(WebView v, WebResourceRequest req, WebResourceResponse resp) {
            if (req.isForMainFrame() && resp.getStatusCode() >= 500) {
                showOffline("The board answered " + resp.getStatusCode() + " (it may be restarting).");
            }
        }
    }
}

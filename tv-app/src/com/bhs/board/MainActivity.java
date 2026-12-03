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
import android.Manifest;
import android.content.pm.PackageManager;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.speech.tts.TextToSpeech;
import android.webkit.JavascriptInterface;
import java.util.ArrayList;
import java.util.Locale;
import org.json.JSONObject;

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
    private TextToSpeech tts;
    private boolean ttsReady;
    private SpeechRecognizer rec;
    private static final int MIC_REQUEST = 9;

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
        web.addJavascriptInterface(new Bridge(), "BoardApp");
        setContentView(web);
        tts = new TextToSpeech(this, new TextToSpeech.OnInitListener() {
            @Override public void onInit(int status) {
                ttsReady = status == TextToSpeech.SUCCESS;
                if (ttsReady) tts.setLanguage(Locale.US);
            }
        });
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
        // The remote's mic / search button, when the TV hands it to the open app (many do; Google may keep it).
        if (code == KeyEvent.KEYCODE_SEARCH || code == KeyEvent.KEYCODE_VOICE_ASSIST || code == KeyEvent.KEYCODE_ASSIST) {
            if (up) web.evaluateJavascript("window.BoardTV&&BoardTV.voiceKey&&BoardTV.voiceKey()", null);
            return true;
        }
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
        final String[] items = { "Reload", "Float the Tacoma build over the TV", "Float my pictures over the TV",
                "Change the board address…", "Close BHS Board" };
        new AlertDialog.Builder(this)
                .setTitle("BHS Board " + versionName)
                .setItems(items, new DialogInterface.OnClickListener() {
                    @Override public void onClick(DialogInterface dialog, int which) {
                        if (which == 0) load();
                        else if (which == 1) floatWindow(base() + "/mc/?tv=1&mini=1");
                        else if (which == 2) floatWindow(base() + "/pip");
                        else if (which == 3) askAddress();
                        else finish();
                    }
                })
                .show();
    }

    /** The board's own address (scheme + host), whatever page the app was told to open. */
    private String base() {
        android.net.Uri u = android.net.Uri.parse(Web.url(this));
        return u.getScheme() + "://" + u.getAuthority();
    }

    void floatWindow(final String url) {
        if (!PipService.canDraw(this)) {
            new AlertDialog.Builder(this).setTitle("One-time permission needed")
                    .setMessage("The floating window needs \"display over other apps\". Run the board's installer on the laptop again "
                            + "and answer y to that question, or turn it on in the TV's Settings > Apps > Special app access > "
                            + "Display over other apps > BHS Board.")
                    .setPositiveButton("OK", null).show();
            return;
        }
        Intent i = new Intent(this, PipService.class).putExtra(PipService.EXTRA_URL, url);
        if (Build.VERSION.SDK_INT >= 26) startForegroundService(i); else startService(i);
        moveTaskToBack(true);     // out of the way: switch the TV to the PS5 and the window stays on top
    }

    // ---- voice: the remote's mic in, the TV's own voice out ----
    private static final int VOICE_SCREEN = 11;

    /**
     * v3: first the TV's own voice screen (the one YouTube and Google search use): it is the part of Android TV
     * that knows how to open the remote's microphone. Only if this TV has none, the app's own recognizer (v2),
     * which on Brian's Hisense started but never heard anything (3 Dec 2026).
     */
    private void listen() {
        Intent voice = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE, "en-US")
                .putExtra(RecognizerIntent.EXTRA_PROMPT, "Talk to your board")
                .putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1);
        try {
            if (voice.resolveActivity(getPackageManager()) != null) {
                report("voice screen: opening " + voice.resolveActivity(getPackageManager()).flattenToShortString());
                startActivityForResult(voice, VOICE_SCREEN);
                return;
            }
            report("voice screen: none on this TV, trying the app recognizer");
        } catch (Exception e) {
            report("voice screen failed: " + e);
        }
        listenInApp();
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code, result, data);
        if (code != VOICE_SCREEN) return;
        ArrayList<String> r = data == null ? null : data.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS);
        String heard = r == null || r.isEmpty() ? "" : r.get(0);
        report("voice screen result=" + result + " heard=" + (heard.isEmpty() ? "(nothing)" : heard.length() + " chars"));
        if (result == RESULT_OK && !heard.isEmpty()) js("BoardTV.heard", heard, null);
        else js("BoardTV.heard", null, result == RESULT_CANCELED ? "cancelled" : "error-screen-" + result);
    }

    /** A one-line note in the board's log (Railway), so a failure on the TV can be read from anywhere. */
    private void report(final String what) {
        final String line = "[app " + versionName + " sdk " + Build.VERSION.SDK_INT + " " + Build.MANUFACTURER + " " + Build.MODEL + "] " + what;
        ui.post(new Runnable() { @Override public void run() {
            web.evaluateJavascript("window.BoardTV&&BoardTV.log&&BoardTV.log(" + JSONObject.quote(line) + ")", null);
        } });
    }

    private void listenInApp() {
        if (Build.VERSION.SDK_INT >= 23 && checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[] { Manifest.permission.RECORD_AUDIO }, MIC_REQUEST);
            return;
        }
        if (!SpeechRecognizer.isRecognitionAvailable(this)) { report("app recognizer: none"); js("BoardTV.heard", null, "no-recognizer"); return; }
        if (rec == null) {
            rec = SpeechRecognizer.createSpeechRecognizer(this);
            rec.setRecognitionListener(new RecognitionListener() {
                @Override public void onReadyForSpeech(Bundle b) { js("BoardTV.listening", null, "ready"); }
                @Override public void onBeginningOfSpeech() { }
                @Override public void onRmsChanged(float v) { }
                @Override public void onBufferReceived(byte[] b) { }
                @Override public void onEndOfSpeech() { js("BoardTV.listening", null, "thinking"); }
                @Override public void onError(int err) { report("app recognizer error " + err); js("BoardTV.heard", null, "error-" + err); }
                @Override public void onResults(Bundle b) {
                    ArrayList<String> r = b.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                    js("BoardTV.heard", r == null || r.isEmpty() ? "" : r.get(0), null);
                }
                @Override public void onPartialResults(Bundle b) {
                    ArrayList<String> r = b.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                    if (r != null && !r.isEmpty()) js("BoardTV.partial", r.get(0), null);
                }
                @Override public void onEvent(int t, Bundle b) { }
            });
        }
        Intent i = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                .putExtra(RecognizerIntent.EXTRA_LANGUAGE, "en-US")
                .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true);
        rec.startListening(i);
    }

    /** Calls fn(text, err) in the page with both safely quoted. */
    private void js(String fn, String text, String err) {
        final String call = "window.BoardTV&&" + fn + "&&" + fn + "(" + JSONObject.quote(text == null ? "" : text) + ","
                + (err == null ? "null" : JSONObject.quote(err)) + ")";
        ui.post(new Runnable() { @Override public void run() { web.evaluateJavascript(call, null); } });
    }

    @Override public void onRequestPermissionsResult(int code, String[] perms, int[] results) {
        if (code != MIC_REQUEST) return;
        if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) listenInApp();
        else js("BoardTV.heard", null, "no-permission");
    }

    /** window.BoardApp in the page. */
    final class Bridge {
        @JavascriptInterface public String version() { return versionName; }
        @JavascriptInterface public void listen() { ui.post(new Runnable() { @Override public void run() { MainActivity.this.listen(); } }); }
        @JavascriptInterface public void stopListening() { ui.post(new Runnable() { @Override public void run() { if (rec != null) rec.stopListening(); } }); }
        @JavascriptInterface public boolean say(String text) {
            if (!ttsReady) return false;
            tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, "board");
            return true;
        }
        @JavascriptInterface public void hush() { if (ttsReady) tts.stop(); }
        @JavascriptInterface public void floatUrl(final String path) {
            ui.post(new Runnable() { @Override public void run() { floatWindow(base() + (path.startsWith("/") ? path : "/" + path)); } });
        }
        @JavascriptInterface public boolean canFloat() { return PipService.canDraw(MainActivity.this); }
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
        if (rec != null) rec.destroy();
        if (tts != null) tts.shutdown();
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

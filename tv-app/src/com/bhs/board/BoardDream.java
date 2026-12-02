package com.bhs.board;

import android.os.Handler;
import android.os.Looper;
import android.service.dreams.DreamService;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebView;
import android.webkit.WebViewClient;

/**
 * The board as the TV's screen saver: when the TV sits idle it shows the board instead of photos.
 * Look only: any button wakes the TV, as with any screen saver. Same cookie as the app, so a TV
 * connected once in the app is connected here too.
 */
public class BoardDream extends DreamService {
    private WebView web;
    private final Handler ui = new Handler(Looper.getMainLooper());

    @Override
    public void onAttachedToWindow() {
        super.onAttachedToWindow();
        setInteractive(false);
        setFullscreen(true);
        setScreenBright(true);
        String v = "?";
        try { v = getPackageManager().getPackageInfo(getPackageName(), 0).versionName; } catch (Exception ignored) { }
        web = Web.make(this, v + " dream");
        web.setWebViewClient(new WebViewClient() {
            @Override public void onReceivedError(WebView w, WebResourceRequest req, WebResourceError err) {
                if (req.isForMainFrame()) {
                    w.loadDataWithBaseURL(null, Web.offlinePage(String.valueOf(err.getDescription()), Web.url(BoardDream.this)),
                            "text/html", "utf-8", null);
                    ui.postDelayed(new Runnable() { @Override public void run() { if (web != null) web.loadUrl(Web.url(BoardDream.this)); } }, 15000);
                }
            }
        });
        setContentView(web);
    }

    @Override
    public void onDreamingStarted() {
        super.onDreamingStarted();
        if (web != null) web.loadUrl(Web.url(this));
    }

    @Override
    public void onDetachedFromWindow() {
        ui.removeCallbacksAndMessages(null);
        if (web != null) { web.destroy(); web = null; }
        super.onDetachedFromWindow();
    }
}

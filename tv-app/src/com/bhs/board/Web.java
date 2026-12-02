package com.bhs.board;

import android.content.Context;
import android.content.SharedPreferences;
import android.webkit.CookieManager;
import android.webkit.WebSettings;
import android.webkit.WebView;

/** The one WebView setup the app and the screen saver share (same cookie, so one pairing covers both). */
final class Web {
    static final String DEFAULT_URL = "https://web-production-c790a.up.railway.app/tv";
    static final int BG = 0xFF121417;

    private Web() { }

    static SharedPreferences prefs(Context c) { return c.getSharedPreferences("board", Context.MODE_PRIVATE); }

    static String url(Context c) { return prefs(c).getString("url", DEFAULT_URL); }

    static WebView make(Context c, String version) {
        WebView w = new WebView(c);
        w.setBackgroundColor(BG);
        WebSettings s = w.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setUserAgentString(s.getUserAgentString() + " BHSBoard/" + version);
        CookieManager.getInstance().setAcceptCookie(true);
        return w;
    }

    static String offlinePage(String why, String url) {
        return "<!doctype html><meta name=viewport content='width=device-width'>"
                + "<body style='margin:0;background:#121417;color:#eceae4;font:24px system-ui,sans-serif;"
                + "display:flex;align-items:center;justify-content:center;height:100vh;text-align:center'>"
                + "<div><div style='color:#e3a23b;font-size:40px;margin-bottom:20px'>The board can't be reached</div>"
                + "<div>" + esc(why) + "</div>"
                + "<div style='color:#8f959c;margin-top:28px;font-size:20px'>Trying again every few seconds."
                + "<br>OK tries now &middot; hold Back for the menu<br>" + esc(url) + "</div></div>";
    }

    static String esc(String s) {
        return String.valueOf(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;");
    }
}

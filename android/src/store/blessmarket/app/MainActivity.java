package store.blessmarket.app;

import android.Manifest;
import android.app.Activity;
import android.app.DownloadManager;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.ResolveInfo;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.util.Base64;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.webkit.CookieManager;
import android.webkit.GeolocationPermissions;
import android.webkit.PermissionRequest;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;
import android.window.OnBackInvokedCallback;
import android.window.OnBackInvokedDispatcher;

import java.security.SecureRandom;
import java.util.List;

public class MainActivity extends Activity {

    private static final String HOME_URL = "https://www.blessmarket.store/";
    private static final int REQ_FILE = 1;
    private static final int REQ_LOCATION = 2;
    private static final int REQ_CAMERA = 3;
    private static final String PREFS = "signin";
    private static final String CHROME = "com.android.chrome";

    private WebView webView;
    private GestureLayout root;
    private ProgressBar progress;
    private View offlineView;
    private ValueCallback<Uri[]> fileCallback;
    private GeolocationPermissions.Callback geoCallback;
    private String geoOrigin;
    private PermissionRequest cameraRequest;
    private Object backCallback; // OnBackInvokedCallback on API 33+
    private boolean backRegistered;
    private boolean pageError;
    private String failedUrl;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        webView = new WebView(this);
        root = new GestureLayout(this, webView, new GestureLayout.Listener() {
            @Override public void onRefresh() {
                if (offlineView.getVisibility() == View.VISIBLE) {
                    webView.loadUrl(failedUrl != null ? failedUrl : HOME_URL);
                } else {
                    webView.reload();
                }
            }
            @Override public void onBack() { goBackOrLeave(); }
            @Override public boolean coverShowing() { return offlineView.getVisibility() == View.VISIBLE; }
        });
        root.setBackgroundColor(Color.WHITE);
        root.addView(webView, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(100);
        FrameLayout.LayoutParams plp = new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(4), Gravity.TOP);
        root.addView(progress, plp);

        offlineView = buildOfflineView();
        offlineView.setVisibility(View.GONE);
        root.addView(offlineView, new FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));

        // Keep content clear of the status and navigation bars (edge-to-edge on Android 15+).
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            int l, t, r, b;
            if (Build.VERSION.SDK_INT >= 30) {
                android.graphics.Insets i = insets.getInsets(
                        WindowInsets.Type.systemBars() | WindowInsets.Type.ime()
                                | WindowInsets.Type.displayCutout());
                l = i.left; t = i.top; r = i.right; b = i.bottom;
            } else {
                l = insets.getSystemWindowInsetLeft(); t = insets.getSystemWindowInsetTop();
                r = insets.getSystemWindowInsetRight(); b = insets.getSystemWindowInsetBottom();
            }
            v.setPadding(l, t, r, b);
            return insets;
        });
        if (Build.VERSION.SDK_INT >= 35) {
            root.setBackgroundColor(Color.parseColor("#C2185B")); // shows behind the status bar
            webView.setBackgroundColor(Color.WHITE);
        }

        setContentView(root);
        setupWebView();

        if (Build.VERSION.SDK_INT >= 33) {
            backCallback = (OnBackInvokedCallback) () -> {
                if (webView.canGoBack()) webView.goBack();
                updateBackCallback();
            };
        }

        if (savedInstanceState != null) {
            webView.restoreState(savedInstanceState);
        } else {
            webView.loadUrl(startUrl(getIntent()));
        }
    }

    private String startUrl(Intent intent) {
        Uri data = intent != null ? intent.getData() : null;
        String signIn = signInReturnUrl(data);
        if (signIn != null) return signIn;
        if (data != null && isOwnSite(data)) return data.toString();
        return HOME_URL;
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        Uri data = intent.getData();
        String signIn = signInReturnUrl(data);
        if (signIn != null) webView.loadUrl(signIn);
        else if (data != null && isGoogleStart(data)) startGoogleSignIn(data);
        else if (data != null && isOwnSite(data)) webView.loadUrl(data.toString());
    }

    // --- Google sign-in -------------------------------------------------------------------
    // Google sign-in can't see the phone's Google accounts from inside the app (and Google
    // blocks it in app web views), so it runs in the phone's browser, which already has them.
    // The site then sends the browser back here with blessmarket://auth?token=..., and the app
    // trades that token for a session in its own window. The token only works together with
    // the secret below, which never leaves the app except to the site itself.

    private static boolean isGoogleStart(Uri uri) {
        String path = uri.getPath() == null ? "" : uri.getPath();
        return isOwnSite(uri) && (path.equals("/accounts/google/") || path.equals("/accounts/google"));
    }

    private void startGoogleSignIn(Uri uri) {
        byte[] raw = new byte[24];
        new SecureRandom().nextBytes(raw);
        String secret = Base64.encodeToString(raw, Base64.URL_SAFE | Base64.NO_PADDING | Base64.NO_WRAP);
        getSharedPreferences(PREFS, MODE_PRIVATE).edit()
                .putString("secret", secret)
                .putLong("at", System.currentTimeMillis())
                .apply();
        Uri url = uri.buildUpon().appendQueryParameter("app", secret).build();

        Intent intent = new Intent(Intent.ACTION_VIEW, url);
        intent.addCategory(Intent.CATEGORY_BROWSABLE);
        // Ask for a Custom Tab (browser window over the app) without the androidx library.
        Bundle extras = new Bundle();
        extras.putBinder("android.support.customtabs.extra.SESSION", null);
        intent.putExtras(extras);
        intent.putExtra("android.support.customtabs.extra.TOOLBAR_COLOR", Color.parseColor("#C2185B"));
        intent.putExtra("android.support.customtabs.extra.TITLE_VISIBILITY", 1);
        String browser = pickBrowser();
        if (browser != null) intent.setPackage(browser);
        try {
            startActivity(intent);
        } catch (ActivityNotFoundException e) {
            Toast.makeText(this, "Please install a web browser such as Chrome to sign in with Google",
                    Toast.LENGTH_LONG).show();
        }
    }

    /** A browser to send the sign-in to: the default one, else Chrome, else any (never this app). */
    private String pickBrowser() {
        PackageManager pm = getPackageManager();
        Intent probe = new Intent(Intent.ACTION_VIEW, Uri.parse("https://example.com/"));
        probe.addCategory(Intent.CATEGORY_BROWSABLE);
        ResolveInfo def = pm.resolveActivity(probe, PackageManager.MATCH_DEFAULT_ONLY);
        String defPkg = def != null && def.activityInfo != null ? def.activityInfo.packageName : null;
        List<ResolveInfo> all = pm.queryIntentActivities(probe, Build.VERSION.SDK_INT >= 23
                ? PackageManager.MATCH_ALL : 0);
        boolean defIsBrowser = false, hasChrome = false;
        String first = null;
        for (ResolveInfo ri : all) {
            String pkg = ri.activityInfo.packageName;
            if (pkg.equals(getPackageName())) continue;
            if (first == null) first = pkg;
            if (pkg.equals(defPkg)) defIsBrowser = true;
            if (pkg.equals(CHROME)) hasChrome = true;
        }
        if (defIsBrowser) return defPkg;
        if (hasChrome) return CHROME;
        return first;
    }

    /** The URL that signs the app in after the browser sends us back, or null. */
    private String signInReturnUrl(Uri data) {
        if (data == null || !"blessmarket".equals(data.getScheme()) || !"auth".equals(data.getHost())) {
            return null;
        }
        SharedPreferences prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        String secret = prefs.getString("secret", null);
        long at = prefs.getLong("at", 0);
        prefs.edit().clear().apply();
        String token = data.getQueryParameter("token");
        if (secret == null || token == null || System.currentTimeMillis() - at > 15 * 60 * 1000) {
            Toast.makeText(this, "That sign-in has expired. Please try again.", Toast.LENGTH_LONG).show();
            return null;
        }
        String current = webView != null ? webView.getUrl() : null;
        Uri base = current != null && isOwnSite(Uri.parse(current)) ? Uri.parse(current) : Uri.parse(HOME_URL);
        return new Uri.Builder().scheme("https").authority(base.getAuthority())
                .path("/accounts/app-login/")
                .appendQueryParameter("token", token)
                .appendQueryParameter("n", secret)
                .build().toString();
    }

    private void setupWebView() {
        WebSettings s = webView.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setGeolocationEnabled(true);
        s.setLoadWithOverviewMode(true);
        s.setUseWideViewPort(true);
        s.setSupportZoom(false);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        s.setUserAgentString(s.getUserAgentString() + " BlessMarketApp/1.0");

        CookieManager cm = CookieManager.getInstance();
        cm.setAcceptCookie(true);
        cm.setAcceptThirdPartyCookies(webView, true);

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return handleUrl(request.getUrl());
            }

            @Override
            public void onPageStarted(WebView view, String url, Bitmap favicon) {
                pageError = false;
                progress.setVisibility(View.VISIBLE);
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                progress.setVisibility(View.GONE);
                root.setRefreshing(false);
                if (!pageError) offlineView.setVisibility(View.GONE);
                CookieManager.getInstance().flush();
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) {
                    pageError = true;
                    failedUrl = request.getUrl().toString();
                    offlineView.setVisibility(View.VISIBLE);
                    root.setRefreshing(false);
                }
            }

            @Override
            public void doUpdateVisitedHistory(WebView view, String url, boolean isReload) {
                updateBackCallback();
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onProgressChanged(WebView view, int newProgress) {
                progress.setProgress(newProgress);
            }

            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                             FileChooserParams params) {
                if (fileCallback != null) fileCallback.onReceiveValue(null);
                fileCallback = callback;
                Intent intent = params.createIntent();
                if (params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE) {
                    intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                }
                try {
                    startActivityForResult(Intent.createChooser(intent, "Choose file"), REQ_FILE);
                } catch (ActivityNotFoundException e) {
                    fileCallback = null;
                    Toast.makeText(MainActivity.this, "No app can pick files", Toast.LENGTH_SHORT).show();
                    return false;
                }
                return true;
            }

            @Override
            public void onGeolocationPermissionsShowPrompt(String origin,
                                                           GeolocationPermissions.Callback callback) {
                if (hasLocationPermission()) {
                    callback.invoke(origin, true, false);
                } else {
                    geoOrigin = origin;
                    geoCallback = callback;
                    requestPermissions(new String[]{
                            Manifest.permission.ACCESS_FINE_LOCATION,
                            Manifest.permission.ACCESS_COARSE_LOCATION}, REQ_LOCATION);
                }
            }

            @Override
            public void onPermissionRequest(PermissionRequest request) {
                // Only our own pages, and only the camera (the point of sale's barcode scanner).
                String host = request.getOrigin() == null ? "" : String.valueOf(request.getOrigin().getHost());
                boolean ours = host.equals("blessmarket.store") || host.endsWith(".blessmarket.store");
                boolean videoOnly = false;
                for (String r : request.getResources()) {
                    if (PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(r)) videoOnly = true;
                    else { videoOnly = false; break; }
                }
                if (!ours || !videoOnly) {
                    request.deny();
                    return;
                }
                if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                    request.grant(new String[]{PermissionRequest.RESOURCE_VIDEO_CAPTURE});
                } else {
                    if (cameraRequest != null) cameraRequest.deny();
                    cameraRequest = request;
                    requestPermissions(new String[]{Manifest.permission.CAMERA}, REQ_CAMERA);
                }
            }
        });

        webView.setDownloadListener((url, userAgent, contentDisposition, mimeType, length) -> {
            try {
                DownloadManager.Request req = new DownloadManager.Request(Uri.parse(url));
                String name = URLUtil.guessFileName(url, contentDisposition, mimeType);
                req.setMimeType(mimeType);
                req.addRequestHeader("Cookie", CookieManager.getInstance().getCookie(url));
                req.addRequestHeader("User-Agent", userAgent);
                req.setTitle(name);
                req.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
                req.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name);
                ((DownloadManager) getSystemService(DOWNLOAD_SERVICE)).enqueue(req);
                Toast.makeText(this, "Downloading " + name, Toast.LENGTH_SHORT).show();
            } catch (Exception e) {
                openExternal(Uri.parse(url));
            }
        });
    }

    /** Return true if the WebView should NOT load the URL itself. */
    private boolean handleUrl(Uri uri) {
        String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase();
        if (scheme.equals("http") || scheme.equals("https")) {
            if (isGoogleStart(uri)) {
                startGoogleSignIn(uri);
                return true;
            }
            String host = uri.getHost() == null ? "" : uri.getHost().toLowerCase();
            // WhatsApp / maps links go to their apps; everything else (site pages,
            // payment pages, sign-in) stays in the app so the session is kept.
            if (host.equals("wa.me") || host.endsWith("whatsapp.com")
                    || host.equals("maps.google.com") || host.equals("maps.app.goo.gl")) {
                openExternal(uri);
                return true;
            }
            return false;
        }
        if (scheme.equals("intent")) {
            try {
                Intent intent = Intent.parseUri(uri.toString(), Intent.URI_INTENT_SCHEME);
                intent.addCategory(Intent.CATEGORY_BROWSABLE);
                intent.setComponent(null);
                intent.setSelector(null);
                startActivity(intent);
            } catch (Exception e) {
                String fallback = null;
                try {
                    fallback = Intent.parseUri(uri.toString(), Intent.URI_INTENT_SCHEME)
                            .getStringExtra("browser_fallback_url");
                } catch (Exception ignored) { }
                if (fallback != null) webView.loadUrl(fallback);
            }
            return true;
        }
        // tel:, mailto:, sms:, whatsapp:, geo: ...
        openExternal(uri);
        return true;
    }

    private void openExternal(Uri uri) {
        try {
            Intent intent = new Intent(Intent.ACTION_VIEW, uri);
            intent.addCategory(Intent.CATEGORY_BROWSABLE);
            startActivity(intent);
        } catch (ActivityNotFoundException e) {
            Toast.makeText(this, "No app found to open this link", Toast.LENGTH_SHORT).show();
        }
    }

    private static boolean isOwnSite(Uri uri) {
        String host = uri.getHost() == null ? "" : uri.getHost().toLowerCase();
        return "https".equalsIgnoreCase(uri.getScheme())
                && (host.equals("blessmarket.store") || host.equals("www.blessmarket.store"));
    }

    private boolean hasLocationPermission() {
        return checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
                || checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(requestCode, permissions, results);
        if (requestCode == REQ_LOCATION && geoCallback != null) {
            geoCallback.invoke(geoOrigin, hasLocationPermission(), false);
            geoCallback = null;
            geoOrigin = null;
        }
        if (requestCode == REQ_CAMERA && cameraRequest != null) {
            if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                cameraRequest.grant(new String[]{PermissionRequest.RESOURCE_VIDEO_CAPTURE});
            } else {
                cameraRequest.deny();
            }
            cameraRequest = null;
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_FILE && fileCallback != null) {
            Uri[] result = null;
            if (resultCode == RESULT_OK && data != null) {
                if (data.getClipData() != null) {
                    int n = data.getClipData().getItemCount();
                    result = new Uri[n];
                    for (int i = 0; i < n; i++) result[i] = data.getClipData().getItemAt(i).getUri();
                } else if (data.getData() != null) {
                    result = new Uri[]{data.getData()};
                }
            }
            fileCallback.onReceiveValue(result);
            fileCallback = null;
        }
    }

    private void updateBackCallback() {
        if (Build.VERSION.SDK_INT < 33 || backCallback == null) return;
        OnBackInvokedDispatcher d = getOnBackInvokedDispatcher();
        boolean want = webView.canGoBack();
        if (want && !backRegistered) {
            d.registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT,
                    (OnBackInvokedCallback) backCallback);
            backRegistered = true;
        } else if (!want && backRegistered) {
            d.unregisterOnBackInvokedCallback((OnBackInvokedCallback) backCallback);
            backRegistered = false;
        }
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }

    /** The in-app edge swipe: back a page, or on the first page put the app away like Android does. */
    private void goBackOrLeave() {
        if (webView.canGoBack()) {
            webView.goBack();
            updateBackCallback();
        } else {
            moveTaskToBack(true);
        }
    }

    private View buildOfflineView() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setGravity(Gravity.CENTER);
        box.setBackgroundColor(Color.WHITE);
        box.setPadding(dp(32), dp(32), dp(32), dp(32));
        box.setClickable(true);

        TextView title = new TextView(this);
        title.setText("You're offline");
        title.setTextSize(22);
        title.setTextColor(Color.parseColor("#222222"));
        title.setGravity(Gravity.CENTER);
        box.addView(title);

        TextView msg = new TextView(this);
        msg.setText("Check your internet connection and try again.");
        msg.setTextSize(15);
        msg.setTextColor(Color.parseColor("#666666"));
        msg.setGravity(Gravity.CENTER);
        msg.setPadding(0, dp(8), 0, dp(24));
        box.addView(msg);

        Button retry = new Button(this);
        retry.setText("Try again");
        retry.setTextColor(Color.WHITE);
        retry.setBackgroundColor(Color.parseColor("#EC407A"));
        retry.setPadding(dp(24), 0, dp(24), 0);
        retry.setOnClickListener(v -> {
            // Load the URL that failed again; reload() would only reload WebView's error page.
            webView.loadUrl(failedUrl != null ? failedUrl : HOME_URL);
        });
        box.addView(retry, new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        return box;
    }

    private int dp(int v) {
        return Math.round(v * getResources().getDisplayMetrics().density);
    }

    @Override
    protected void onSaveInstanceState(Bundle outState) {
        super.onSaveInstanceState(outState);
        webView.saveState(outState);
    }

    @Override
    protected void onPause() {
        super.onPause();
        CookieManager.getInstance().flush();
        webView.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        webView.onResume();
    }

    @Override
    protected void onDestroy() {
        webView.destroy();
        super.onDestroy();
    }
}

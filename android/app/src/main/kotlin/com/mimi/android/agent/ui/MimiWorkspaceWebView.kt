package com.mimi.android.agent.ui

import android.annotation.SuppressLint
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Color as AndroidColor
import android.net.Uri
import android.os.Handler
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import com.mimi.android.agent.remote.MimiRemoteUrlPolicy
import com.mimi.android.agent.remote.RemoteAuthMode
import com.mimi.android.agent.remote.RemoteSessionAuth
import com.mimi.android.agent.theme.MimiColorTheme
import org.json.JSONObject

/**
 * Minimal, least-privilege JS bridge exposed strictly as `window.MimiAndroidBridge`.
 * Dispatches back to the main thread before invoking native UI navigation.
 */
private class MimiAndroidJsBridge(
    private val onOpenSettings: () -> Unit,
) {
    private val mainHandler = Handler(Looper.getMainLooper())

    @JavascriptInterface
    fun openNativeSettings() {
        mainHandler.post {
            onOpenSettings()
        }
    }
}

internal object MimiWorkspaceHostBridgeScript {
    fun build(darkMode: Boolean, colorTheme: MimiColorTheme): String {
        val themeStr = if (darkMode) "dark" else "light"
        val colorThemeCss = when (colorTheme) {
            MimiColorTheme.MIST_BLUE -> "mist-blue"
            MimiColorTheme.QUIET_VIOLET -> "quiet-violet"
        }
        val prefsJson = JSONObject()
            .put("theme", themeStr)
            .put("colorTheme", colorThemeCss)
            .put("presentationMode", "normal")
            .toString()

        return """
            (() => {
              try {
                localStorage.setItem('ui26.preferences.display.v1', ${JSONObject.quote(prefsJson)});
                const r = document.documentElement;
                if (r) {
                  r.dataset.themeMode = ${JSONObject.quote(themeStr)};
                  r.dataset.theme = ${if (darkMode) "'dark'" else "''"};
                  r.dataset.colorTheme = ${JSONObject.quote(colorThemeCss)};
                  r.dataset.mimiPlatform = 'android-client';
                  r.dataset.mimiShell = 'mobile';
                  r.dataset.mimiWorkspace = 'unified';
                }
                window.__mimiHost = Object.freeze({
                  platform: 'android-webview',
                  contract: 'mimi-ui/1',
                  channel: 'android',
                  openConnectionSettings: () => window.MimiAndroidBridge?.openNativeSettings()
                });
                const foot = document.querySelector('.roster-foot');
                if (foot && !foot.querySelector('[data-android-native-settings]')) {
                  const btn = document.createElement('button');
                  btn.type = 'button';
                  btn.className = 'ghost';
                  btn.style.marginLeft = 'auto';
                  btn.dataset.androidNativeSettings = '1';
                  btn.setAttribute('aria-label', '连接与设备设置');
                  btn.setAttribute('title', '连接与设备设置');
                  btn.innerHTML = '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="6" rx="2"/><rect x="3" y="14" width="18" height="6" rx="2"/><circle cx="7" cy="7" r="1" fill="currentColor" stroke="none"/><circle cx="7" cy="17" r="1" fill="currentColor" stroke="none"/></svg>';
                  btn.addEventListener('click', (e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    window.MimiAndroidBridge?.openNativeSettings();
                  });
                  const gear = foot.querySelector('.rs-foot-gear');
                  if (gear) foot.insertBefore(btn, gear);
                  else foot.appendChild(btn);
                }
              } catch (e) {}
            })();
        """.trimIndent()
    }
}

/**
 * Level 0 fullscreen Mimi Web Workspace backed by Android [WebView].
 *
 * Security & UX invariants:
 * - Zero permanent native top chrome, URL bar, or bottom tab bar.
 * - Loads and navigates strictly inside the authorized Mimi Core origin.
 * - Bootstraps session cookie (`ui26_remote_session` or `ui26_session`) and Bearer header cleanly.
 * - Exposes `window.MimiAndroidBridge.openNativeSettings()` and `window.__mimiHost` while setting
 *   `dataset.mimiShell = 'mobile'` and `dataset.mimiWorkspace = 'unified'` for the ChatGPT Mobile
 *   single-row header + 82% slide drawer layout.
 * - Displays an unobtrusive slim top reconnect bar strictly when offline or on main-frame error.
 */
@SuppressLint("SetJavaScriptEnabled")
@Composable
fun MimiWorkspaceWebView(
    baseUrl: String,
    auth: RemoteSessionAuth,
    selectedSessionId: String?,
    darkMode: Boolean,
    colorTheme: MimiColorTheme,
    networkOnline: Boolean,
    refreshNonce: Int,
    onRequestReconnect: () -> Unit,
    onOpenSettings: () -> Unit,
    isHidden: Boolean = false,
    modifier: Modifier = Modifier,
) {
    val cleanBaseUrl = remember(baseUrl) { MimiRemoteUrlPolicy.sanitizeBaseUrl(baseUrl) }
    if (cleanBaseUrl == null || !auth.isAuthenticated) {
        return
    }

    val latestCleanBaseUrl by rememberUpdatedState(cleanBaseUrl)
    val latestAuth by rememberUpdatedState(auth)
    val latestSelectedSessionId by rememberUpdatedState(selectedSessionId)
    val latestDarkMode by rememberUpdatedState(darkMode)
    val latestColorTheme by rememberUpdatedState(colorTheme)
    val latestOnOpenSettings by rememberUpdatedState(onOpenSettings)

    var webViewRef by remember { mutableStateOf<WebView?>(null) }
    var canGoBack by remember { mutableStateOf(false) }
    var loadingProgress by remember { mutableIntStateOf(0) }
    var isLoading by remember { mutableStateOf(true) }
    var pageError by remember { mutableStateOf<String?>(null) }
    var pageFinished by remember { mutableStateOf(false) }
    var loadedSignature by remember { mutableStateOf<String?>(null) }
    var openedSessionId by remember { mutableStateOf<String?>(null) }

    BackHandler(enabled = canGoBack && !isHidden) {
        webViewRef?.goBack()
    }

    fun applyThemeAndHostBridge(wv: WebView, dark: Boolean = latestDarkMode, theme: MimiColorTheme = latestColorTheme) {
        wv.setBackgroundColor(if (dark) AndroidColor.BLACK else AndroidColor.parseColor("#F2F3F7"))
        wv.evaluateJavascript(MimiWorkspaceHostBridgeScript.build(darkMode = dark, colorTheme = theme), null)
    }

    fun openSessionInWorkspace(wv: WebView, sessionId: String) {
        val quotedId = JSONObject.quote(sessionId)
        val js = """
            (async () => {
              try {
                for (let i = 0; i < 60 && !window.ui26?.ready; i++) {
                  await new Promise(r => setTimeout(r, 150));
                }
                if (window.ui26?.ready && window.ui26?.ctx?.dispatch) {
                  await window.ui26.ctx.dispatch('chat:open', { session_id: $quotedId });
                }
              } catch (e) {}
            })();
        """.trimIndent()
        wv.evaluateJavascript(js, null)
    }

    fun loadAuthorizedEntry(wv: WebView, targetBase: String, targetAuth: RemoteSessionAuth) {
        val cookieManager = CookieManager.getInstance()
        cookieManager.setAcceptCookie(true)
        cookieManager.setAcceptThirdPartyCookies(wv, false)
        val isHttps = MimiRemoteUrlPolicy.isHttpsUrl(targetBase)
        val secureAttr = if (isHttps) "; Secure" else ""
        val extraHeaders = linkedMapOf<String, String>()
        when (targetAuth.authMode) {
            RemoteAuthMode.REMOTE_SESSION_TOKEN -> {
                val token = targetAuth.token.orEmpty()
                cookieManager.setCookie(targetBase, "ui26_remote_session=$token; Path=/; SameSite=Strict$secureAttr")
                extraHeaders["Authorization"] = "Bearer $token"
            }
            RemoteAuthMode.LOCAL_LOGIN_COOKIE -> {
                val cookiePair = targetAuth.cookiePair.orEmpty()
                cookieManager.setCookie(targetBase, "$cookiePair; Path=/; SameSite=Strict$secureAttr")
            }
            RemoteAuthMode.NONE -> Unit
        }
        cookieManager.flush()
        pageError = null
        pageFinished = false
        openedSessionId = null
        isLoading = true
        wv.loadUrl("$targetBase/", extraHeaders)
    }

    LaunchedEffect(darkMode, colorTheme, pageFinished) {
        val wv = webViewRef ?: return@LaunchedEffect
        if (pageFinished) {
            applyThemeAndHostBridge(wv, dark = darkMode, theme = colorTheme)
        }
    }

    LaunchedEffect(selectedSessionId, pageFinished) {
        val wv = webViewRef ?: return@LaunchedEffect
        val sid = selectedSessionId ?: return@LaunchedEffect
        if (pageFinished && openedSessionId != sid) {
            openedSessionId = sid
            openSessionInWorkspace(wv, sid)
        }
    }

    LaunchedEffect(cleanBaseUrl, auth, refreshNonce) {
        val wv = webViewRef ?: return@LaunchedEffect
        val sig = "$cleanBaseUrl|${auth.authMode}|${auth.tokenId}|${auth.principal}|$refreshNonce"
        if (loadedSignature != sig) {
            loadedSignature = sig
            loadAuthorizedEntry(wv, cleanBaseUrl, auth)
        }
    }

    DisposableEffect(Unit) {
        onDispose {
            webViewRef?.let { wv ->
                runCatching { wv.removeJavascriptInterface("MimiAndroidBridge") }
                wv.stopLoading()
                wv.destroy()
            }
            webViewRef = null
        }
    }

    Column(modifier = modifier.fillMaxSize()) {
        // Slim reconnect bar strictly when offline or main-frame error occurs
        if (!networkOnline || pageError != null) {
            Surface(
                color = MaterialTheme.colorScheme.errorContainer,
                modifier = Modifier
                    .fillMaxWidth()
                    .semantics { contentDescription = "连接异常提示栏" },
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 12.dp, vertical = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Icon(
                        imageVector = Icons.Filled.Warning,
                        contentDescription = null,
                        tint = MaterialTheme.colorScheme.onErrorContainer,
                        modifier = Modifier.size(16.dp),
                    )
                    Text(
                        text = pageError ?: "网络已断开，恢复后可点击重连",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onErrorContainer,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f),
                    )
                    TextButton(
                        onClick = {
                            onRequestReconnect()
                            val wv = webViewRef
                            if (wv != null) {
                                loadAuthorizedEntry(wv, latestCleanBaseUrl, latestAuth)
                            }
                        },
                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 0.dp),
                    ) {
                        Text(
                            text = "重连",
                            style = MaterialTheme.typography.labelMedium,
                            color = MaterialTheme.colorScheme.onErrorContainer,
                        )
                    }
                    IconButton(
                        onClick = onOpenSettings,
                        modifier = Modifier
                            .size(32.dp)
                            .semantics { contentDescription = "打开设置与连接" },
                    ) {
                        Icon(
                            imageVector = Icons.Filled.Settings,
                            contentDescription = "设置与连接",
                            tint = MaterialTheme.colorScheme.onErrorContainer,
                            modifier = Modifier.size(18.dp),
                        )
                    }
                }
            }
        }

        Box(
            modifier = Modifier
                .weight(1f)
                .fillMaxWidth(),
        ) {
            AndroidView(
                modifier = Modifier.fillMaxSize(),
                factory = { ctx ->
                    WebView(ctx).apply {
                        layoutParams = ViewGroup.LayoutParams(
                            ViewGroup.LayoutParams.MATCH_PARENT,
                            ViewGroup.LayoutParams.MATCH_PARENT,
                        )
                        setBackgroundColor(if (latestDarkMode) AndroidColor.BLACK else AndroidColor.parseColor("#F2F3F7"))
                        settings.javaScriptEnabled = true
                        settings.domStorageEnabled = true
                        settings.allowFileAccess = false
                        settings.allowContentAccess = false
                        settings.mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
                        settings.cacheMode = WebSettings.LOAD_NO_CACHE
                        settings.setSupportMultipleWindows(false)
                        settings.userAgentString = "${settings.userAgentString} MimiAndroidClient/1.8"

                        addJavascriptInterface(
                            MimiAndroidJsBridge(
                                onOpenSettings = {
                                    val currentUrl = this.url
                                    if (currentUrl == null || MimiRemoteUrlPolicy.isAuthorizedOrigin(currentUrl, latestCleanBaseUrl)) {
                                        latestOnOpenSettings()
                                    }
                                },
                            ),
                            "MimiAndroidBridge",
                        )

                        webChromeClient = object : WebChromeClient() {
                            override fun onProgressChanged(view: WebView?, newProgress: Int) {
                                loadingProgress = newProgress
                                isLoading = newProgress < 100
                            }
                        }

                        webViewClient = object : WebViewClient() {
                            override fun shouldOverrideUrlLoading(
                                view: WebView?,
                                request: WebResourceRequest?,
                            ): Boolean {
                                val targetUri = request?.url ?: return true
                                val targetStr = targetUri.toString()
                                if (MimiRemoteUrlPolicy.isAuthorizedOrigin(targetStr, latestCleanBaseUrl)) {
                                    return false
                                }
                                // Only open explicit user-initiated external HTTPS links outside WebView;
                                // block javascript:, file:, content:, intent:, and arbitrary cross-origin redirects.
                                if (request.hasGesture() && targetUri.scheme?.equals("https", ignoreCase = true) == true) {
                                    runCatching {
                                        val external = Intent(Intent.ACTION_VIEW, Uri.parse(targetStr)).apply {
                                            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                                        }
                                        ctx.startActivity(external)
                                    }
                                }
                                return true
                            }

                            override fun onPageStarted(view: WebView?, url: String?, favicon: Bitmap?) {
                                isLoading = true
                                pageFinished = false
                                canGoBack = view?.canGoBack() == true
                                if (view != null && MimiRemoteUrlPolicy.isAuthorizedOrigin(url, latestCleanBaseUrl)) {
                                    applyThemeAndHostBridge(view)
                                }
                            }

                            override fun onPageFinished(view: WebView?, url: String?) {
                                isLoading = false
                                pageFinished = true
                                canGoBack = view?.canGoBack() == true
                                if (view != null && MimiRemoteUrlPolicy.isAuthorizedOrigin(url, latestCleanBaseUrl)) {
                                    applyThemeAndHostBridge(view)
                                    latestSelectedSessionId?.let { sid ->
                                        openedSessionId = sid
                                        openSessionInWorkspace(view, sid)
                                    }
                                }
                            }

                            override fun onReceivedError(
                                view: WebView?,
                                request: WebResourceRequest?,
                                error: WebResourceError?,
                            ) {
                                if (request?.isForMainFrame == true) {
                                    isLoading = false
                                    pageError = "工作区连接失败，请检查网络或服务器地址"
                                }
                            }

                            override fun onReceivedHttpError(
                                view: WebView?,
                                request: WebResourceRequest?,
                                errorResponse: WebResourceResponse?,
                            ) {
                                if (request?.isForMainFrame == true) {
                                    val code = errorResponse?.statusCode ?: 0
                                    if (code == 401 || code == 403) {
                                        pageError = "登录状态已失效（HTTP $code），请前往设置重新登录"
                                    } else if (code >= 500) {
                                        pageError = "服务器暂时不可用（HTTP $code），请稍后重连"
                                    }
                                }
                            }
                        }

                        webViewRef = this
                        visibility = if (isHidden) View.INVISIBLE else View.VISIBLE
                        loadedSignature = "$cleanBaseUrl|${auth.authMode}|${auth.tokenId}|${auth.principal}|$refreshNonce"
                        loadAuthorizedEntry(this, cleanBaseUrl, auth)
                    }
                },
                update = { wv ->
                    webViewRef = wv
                    val desiredVisibility = if (isHidden) View.INVISIBLE else View.VISIBLE
                    if (wv.visibility != desiredVisibility) {
                        wv.visibility = desiredVisibility
                    }
                },
            )

            if (isLoading && loadingProgress in 1..99) {
                LinearProgressIndicator(
                    progress = { loadingProgress / 100f },
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(2.dp)
                        .align(Alignment.TopCenter),
                )
            }
        }
    }
}

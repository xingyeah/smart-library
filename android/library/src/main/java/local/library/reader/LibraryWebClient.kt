package local.library.reader

import android.content.ActivityNotFoundException
import android.content.Intent
import android.util.Log
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import java.io.ByteArrayInputStream

private const val LOG_TAG = "LibraryWebClient"
private const val STATUS_METHOD_NOT_ALLOWED = 405
private const val STATUS_BAD_GATEWAY = 502
private const val FIRST_REDIRECT_STATUS = 300
private const val FIRST_NON_REDIRECT_STATUS = 400
private const val STATUS_PARTIAL_CONTENT = 206
private const val DEFAULT_MIME_TYPE = "application/octet-stream"
private const val NO_CACHE = "no-cache"
private val SHELL_PATHS = setOf("/", "/index.html")
private const val HTML_CONTENT_TYPE = "text/html"
private const val UTF8_CHARSET = "utf-8"

/** Self-contained high-contrast fallback when the server is unreachable and `/` has not been cached yet. */
private val OFFLINE_SHELL_HTML = """
<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
  html,body{margin:0;padding:0;width:100%;height:100%;background:#fff;color:#000;
    font-family:-apple-system,BlinkMacSystemFont,"Noto Sans SC",sans-serif;}
  .wrap{box-sizing:border-box;min-height:100%;display:flex;flex-direction:column;
    align-items:center;justify-content:center;padding:32px;text-align:center;}
  h1{margin:0 0 12px;font-size:22px;font-weight:700;}
  p{margin:0 0 28px;font-size:15px;line-height:1.6;color:#222;max-width:340px;}
  .actions{display:flex;gap:14px;flex-wrap:wrap;justify-content:center;}
  button{min-width:128px;min-height:48px;padding:12px 20px;font-size:16px;font-weight:600;
    border:2px solid #000;border-radius:8px;cursor:pointer;}
  .primary{background:#000;color:#fff;}
  .secondary{background:#fff;color:#000;}
</style>
</head>
<body>
<div class="wrap">
  <h1>连不上书库服务器</h1>
  <p>本机还没有缓存书库页面。请检查网络，或在「App 设置」里开启外网访问、修改服务器地址。</p>
  <div class="actions">
    <button class="primary" onclick="send('reconnect')">重新连接</button>
    <button class="secondary" onclick="send('settings')">App 设置</button>
  </div>
</div>
<script>
  function send(action){
    if (window.LibraryNative && window.LibraryNative.post) {
      window.LibraryNative.post(JSON.stringify({action: action}));
    } else if (action === 'reconnect') {
      location.reload();
    }
  }
  send('ready');
</script>
</body>
</html>
""".trimIndent().toByteArray(Charsets.UTF_8)

/** The fake host the page is loaded from; it never reaches the network because every request is answered here. */
const val PAGE_HOST = "library.app"
const val PAGE_URL = "https://$PAGE_HOST/"

/** A page that loaded but never says `ready` (an error page from the server) still gets shown after this. */
const val READY_FALLBACK_MS = 3_000L

/**
 * Serves the page to the web view through [LibraryProxy] (the role `LibrarySchemeHandler` has on iOS), and keeps
 * navigation inside the library: any other address opens in the phone's own browser.
 */
class LibraryWebClient(
    private val proxy: LibraryProxy,
    private val stateScript: () -> String,
    private val onPageReady: () -> Unit,
    private val onCanGoBackChange: (Boolean) -> Unit,
    private val onShellFallback: () -> Unit = {},
) : WebViewClient() {

    override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
        if (request.url.host != PAGE_HOST) return null
        if (request.method != "GET") {
            Log.w(LOG_TAG, "Only GET reaches the interceptor, the page's fetch sends the rest: method=${request.method}")
            return errorResponse(STATUS_METHOD_NOT_ALLOWED)
        }
        val path = request.url.encodedPath.orEmpty().ifEmpty { "/" }
        val pathAndQuery = request.url.encodedQuery?.let { "$path?$it" } ?: path
        return try {
            toWebResponse(path, proxy.handle(ProxyRequest("GET", pathAndQuery, null, request.requestHeaders)))
        } catch (error: Exception) {
            Log.w(LOG_TAG, "Request could not be answered: path=$pathAndQuery", error)
            if (path in SHELL_PATHS) {
                onShellFallback()
                offlineShellResponse()
            } else {
                errorResponse(STATUS_BAD_GATEWAY)
            }
        }
    }

    override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
        if (request.url.host == PAGE_HOST) return false
        try {
            view.context.startActivity(Intent(Intent.ACTION_VIEW, request.url).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        } catch (error: ActivityNotFoundException) {
            Log.w(LOG_TAG, "No app can open the link: url=${request.url}", error)
        }
        return true
    }

    override fun doUpdateVisitedHistory(view: WebView, url: String?, isReload: Boolean) {
        onCanGoBackChange(view.canGoBack())
    }

    override fun onPageFinished(view: WebView, url: String?) {
        view.postDelayed(onPageReady, READY_FALLBACK_MS)
    }

    override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
        if (!request.isForMainFrame) return
        Log.w(LOG_TAG, "Page load failed: code=${error.errorCode} description=${error.description}")
        onPageReady()
    }

    private fun toWebResponse(path: String, response: ProxyResponse): WebResourceResponse {
        val status = usableStatus(path, response.status)
        if (status >= FIRST_NON_REDIRECT_STATUS) {
            Log.w(LOG_TAG, "Answering with an error: path=$path status=$status")
            if (path in SHELL_PATHS) {
                onShellFallback()
                return offlineShellResponse()
            }
        }
        val body = if (path in SHELL_PATHS && status == 200) injectShell(response.body) else response.body
        val headers = response.headers.filterKeys { it != "Content-Type" }.toMutableMap()
        headers["Content-Length"] = body.size.toString()
        // Keep the shell and app assets fresh on update; honor the server's cache headers elsewhere
        val isAppBundle = path in SHELL_PATHS || path.startsWith("/assets/")
        if (isAppBundle || headers["Cache-Control"] == null) headers["Cache-Control"] = NO_CACHE
        val (mimeType, charset) = splitContentType(response.contentType)
        return WebResourceResponse(mimeType, charset, status, reasonFor(status), headers, ByteArrayInputStream(body))
    }

    private fun injectShell(body: ByteArray): ByteArray {
        val html = String(body, Charsets.UTF_8)
        return injectPageScripts(html, stateScript()).toByteArray(Charsets.UTF_8)
    }

    /** `WebResourceResponse` rejects the 3xx range; the client follows redirects itself, so one here is an error. */
    private fun usableStatus(path: String, status: Int): Int {
        if (status !in FIRST_REDIRECT_STATUS until FIRST_NON_REDIRECT_STATUS) return status
        Log.w(LOG_TAG, "Unexpected redirect status: path=$path status=$status")
        return STATUS_BAD_GATEWAY
    }

    private fun offlineShellResponse(): WebResourceResponse = WebResourceResponse(
        HTML_CONTENT_TYPE,
        UTF8_CHARSET,
        200,
        "OK",
        mapOf("Cache-Control" to NO_CACHE, "Content-Length" to OFFLINE_SHELL_HTML.size.toString()),
        ByteArrayInputStream(OFFLINE_SHELL_HTML),
    )

    private fun errorResponse(status: Int): WebResourceResponse =
        WebResourceResponse("text/plain", "utf-8", status, reasonFor(status), emptyMap(), ByteArrayInputStream(ByteArray(0)))

    private fun reasonFor(status: Int): String = when {
        status == STATUS_PARTIAL_CONTENT -> "Partial Content"
        status < FIRST_NON_REDIRECT_STATUS -> "OK"
        else -> "Error"
    }

    private fun splitContentType(contentType: String): Pair<String, String?> {
        val parts = contentType.split(';').map { it.trim() }
        val charset = parts.drop(1).firstOrNull { it.startsWith("charset=", ignoreCase = true) }
        return parts[0].ifEmpty { DEFAULT_MIME_TYPE } to charset?.substringAfter('=')?.trim('"')
    }
}

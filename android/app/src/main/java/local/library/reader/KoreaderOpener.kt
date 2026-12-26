package local.library.reader

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.Settings
import android.util.Log
import androidx.core.content.FileProvider
import java.io.File
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

private const val LOG_TAG = "KoreaderOpener"
private const val SHARED_FOLDER = "Books/my-smart-library"
private val KOREADER_PACKAGES = listOf("org.koreader.launcher", "org.koreader.launcher.fdroid")

/** Downloads the original PDF to shared storage if absent and launches KOReader to open it. */
class KoreaderOpener(
    private val client: ServerClient,
    private val scope: CoroutineScope,
    private val store: KoreaderPdfStore = KoreaderPdfStore(defaultDir()),
) {
    companion object {
        fun defaultDir(): File = File(Environment.getExternalStorageDirectory(), SHARED_FOLDER)
    }
    private val statusState = MutableStateFlow<DownloadStatus?>(null)
    val status: StateFlow<DownloadStatus?> = statusState
    private var activeJob: Job? = null

    fun open(context: Context, bookId: Int) {
        val koPackage = findKoreaderPackage(context.packageManager)
        if (koPackage == null) {
            statusState.value = DownloadStatus("KOReader", 0, 1, error = "未安装 KOReader")
            return
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R && !Environment.isExternalStorageManager()) {
            requestAllFilesAccess(context)
            statusState.value = DownloadStatus("KOReader", 0, 1, error = "请先授予「所有文件访问权限」后再试")
            return
        }
        if (activeJob?.isActive == true) return
        activeJob = scope.launch {
            runOpen(context, koPackage, bookId)
        }
    }

    fun cancel() {
        activeJob?.cancel()
        activeJob = null
        statusState.value = null
    }

    fun dismissError() {
        statusState.value = null
    }

    private suspend fun runOpen(context: Context, koPackage: String, bookId: Int) {
        try {
            val file = if (store.hasValidFile(bookId)) {
                store.fileFor(bookId)
            } else {
                statusState.value = DownloadStatus("PDF 原文件 #$bookId", 0, 100)
                withContext(Dispatchers.IO) {
                    store.ensureDownloaded(bookId) { tmp ->
                        client.downloadToFile("/api/books/$bookId/download", tmp) { done, total ->
                            val pct = if (total > 0) ((done * 100) / total).toInt().coerceIn(0, 100) else 0
                            statusState.value = DownloadStatus("PDF 原文件 #$bookId", pct, 100)
                        }
                    }
                }
            }
            statusState.value = null
            withContext(Dispatchers.Main) { launchKoreader(context, koPackage, file) }
        } catch (error: CancellationException) {
            statusState.value = null
            throw error
        } catch (error: IOException) {
            Log.w(LOG_TAG, "Failed to prepare PDF for KOReader: bookId=$bookId", error)
            statusState.value = DownloadStatus("KOReader", 0, 1, error = "下载失败：${error.message}")
        }
    }

    private fun launchKoreader(context: Context, koPackage: String, file: File) {
        val uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", file)
        val intent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "application/pdf")
            setPackage(koPackage)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        try {
            context.startActivity(intent)
        } catch (error: ActivityNotFoundException) {
            statusState.value = DownloadStatus("KOReader", 0, 1, error = "无法打开 KOReader：${error.message}")
        }
    }

    private fun requestAllFilesAccess(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return
        val intent = Intent(Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION).apply {
            data = Uri.parse("package:${context.packageName}")
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        context.startActivity(intent)
    }

    private fun findKoreaderPackage(pm: PackageManager): String? =
        KOREADER_PACKAGES.firstOrNull { pkg ->
            try {
                pm.getPackageInfo(pkg, 0)
                true
            } catch (_: PackageManager.NameNotFoundException) {
                false
            }
        }
}

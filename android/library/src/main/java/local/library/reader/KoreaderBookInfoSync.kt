package local.library.reader

import android.os.Build
import android.os.Environment
import android.util.Log
import java.io.IOException
import org.json.JSONException
import org.json.JSONObject

private const val LOG_TAG = "KoreaderBookInfoSync"
private const val STATUS_OK = 200

/**
 * Tells KOReader the titles of the shared books, whose files are named by book id. A missing title is no reason not to
 * open a book, so failures to save one are only logged; the next [saveMissing] tries again.
 * Blocks, so call it from a background thread.
 */
class KoreaderBookInfoSync(private val client: ServerClient, private val store: KoreaderBookStore) {

    @Throws(IOException::class)
    fun fetchDetail(bookId: Int): JSONObject {
        val response = client.get("/api/books/$bookId")
        if (response.status != STATUS_OK) throw DownloadException("服务器返回 ${response.status}")
        return try {
            JSONObject(String(response.body))
        } catch (error: JSONException) {
            throw IOException("书籍信息无法识别", error)
        }
    }

    /** Saves the title in [detail], unless [bookId] has one already (possibly changed in KOReader). */
    @Synchronized
    fun save(bookId: Int, detail: JSONObject) {
        if (store.hasBookInfo(bookId)) return
        try {
            KoreaderBookInfo.fromDetail(detail)?.let { store.saveBookInfo(bookId, it) }
        } catch (error: IOException) {
            Log.w(LOG_TAG, "Could not save the title for KOReader: bookId=$bookId", error)
        }
    }

    /** Saves the titles of the books shared by an earlier version of the app, or while the server did not answer. */
    fun saveMissing() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R && !Environment.isExternalStorageManager()) return
        for (bookId in store.bookIds().filterNot(store::hasBookInfo)) {
            try {
                save(bookId, fetchDetail(bookId))
            } catch (error: IOException) {
                Log.w(LOG_TAG, "No book detail for KOReader: bookId=$bookId", error)
            }
        }
    }
}

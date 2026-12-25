package local.library.reader

import java.io.File
import java.io.IOException

/**
 * Manages shared PDF files for KOReader under `/sdcard/Books/my-smart-library/<bookId>.pdf`
 * using atomic `.tmp` writes so interrupted or truncated downloads never leave corrupt files.
 */
class KoreaderPdfStore(private val rootDir: File) {

    fun fileFor(bookId: Int): File = File(rootDir, "$bookId.pdf")

    fun tempFileFor(bookId: Int): File = File(rootDir, "$bookId.pdf.tmp")

    fun hasValidFile(bookId: Int): Boolean {
        val target = fileFor(bookId)
        return target.isFile && target.length() > 0L
    }

    fun deleteCorrupt(bookId: Int) {
        fileFor(bookId).delete()
        tempFileFor(bookId).delete()
    }

    /**
     * Ensures `<bookId>.pdf` exists via [writer], writing into `<bookId>.pdf.tmp` first and
     * renaming atomically only after [writer] completes without error.
     */
    @Throws(IOException::class)
    fun ensureDownloaded(bookId: Int, writer: (tempFile: File) -> Unit): File {
        val target = fileFor(bookId)
        if (target.isFile && target.length() > 0L) return target
        if (!rootDir.exists() && !rootDir.mkdirs()) {
            throw IOException("无法创建共享目录：${rootDir.absolutePath}")
        }
        val temp = tempFileFor(bookId)
        if (temp.exists()) temp.delete()
        try {
            writer(temp)
            if (!temp.isFile || temp.length() <= 0L) {
                throw IOException("下载文件为空")
            }
            if (target.exists()) target.delete()
            if (!temp.renameTo(target)) {
                throw IOException("无法写入目标文件：${target.absolutePath}")
            }
            return target
        } catch (error: Throwable) {
            temp.delete()
            throw error
        }
    }
}

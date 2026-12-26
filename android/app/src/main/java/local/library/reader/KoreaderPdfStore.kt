package local.library.reader

import java.io.File
import java.io.FileInputStream
import java.io.IOException

private val PDF_MAGIC = "%PDF-".toByteArray(Charsets.US_ASCII)
private const val HEADER_SCAN_BYTES = 1024

/**
 * Manages shared PDF files for KOReader under `/sdcard/Books/my-smart-library/<bookId>.pdf`
 * using atomic `.tmp` writes so interrupted or truncated downloads never leave corrupt files.
 */
class KoreaderPdfStore(private val rootDir: File) {

    fun fileFor(bookId: Int): File = File(rootDir, "$bookId.pdf")

    fun tempFileFor(bookId: Int): File = File(rootDir, "$bookId.pdf.tmp")

    fun hasValidFile(bookId: Int): Boolean = hasPdfMagic(fileFor(bookId))

    fun deleteCorrupt(bookId: Int) {
        fileFor(bookId).delete()
        tempFileFor(bookId).delete()
    }

    /**
     * Ensures `<bookId>.pdf` exists via [writer], writing into `<bookId>.pdf.tmp` first and
     * renaming atomically only after [writer] writes a valid `%PDF-` header.
     */
    @Throws(IOException::class)
    fun ensureDownloaded(bookId: Int, writer: (tempFile: File) -> Unit): File {
        val target = fileFor(bookId)
        if (hasPdfMagic(target)) return target
        if (target.exists()) deleteCorrupt(bookId)
        if (!rootDir.exists() && !rootDir.mkdirs()) {
            throw IOException("无法创建共享目录：${rootDir.absolutePath}")
        }
        val temp = tempFileFor(bookId)
        if (temp.exists()) temp.delete()
        try {
            writer(temp)
            if (!hasPdfMagic(temp)) {
                throw IOException("下载的文件不是有效 PDF")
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

    private fun hasPdfMagic(file: File): Boolean {
        if (!file.isFile || file.length() < PDF_MAGIC.size) return false
        return try {
            val buf = ByteArray(minOf(file.length(), HEADER_SCAN_BYTES.toLong()).toInt())
            val readCount = FileInputStream(file).use { it.read(buf) }
            containsMagic(buf, readCount)
        } catch (_: IOException) {
            false
        }
    }

    private fun containsMagic(buf: ByteArray, length: Int): Boolean {
        val limit = length - PDF_MAGIC.size
        for (i in 0..limit) {
            var matched = true
            for (j in PDF_MAGIC.indices) {
                if (buf[i + j] != PDF_MAGIC[j]) {
                    matched = false
                    break
                }
            }
            if (matched) return true
        }
        return false
    }
}

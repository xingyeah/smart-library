package local.library.reader

import java.io.File
import java.io.IOException

private const val BOOK_INFO_FILE = "custom_metadata.lua"
private val BOOK_FILE_NAME = Regex("""(\d+)\.(${KoreaderFormat.entries.joinToString("|") { it.extension }})""")

/**
 * Manages the original book files for KOReader under `/sdcard/Books/my-smart-library/<bookId>.<format>`
 * using atomic `.tmp` writes so interrupted or truncated downloads never leave corrupt files.
 */
class KoreaderBookStore(private val rootDir: File) {

    fun fileFor(bookId: Int, format: KoreaderFormat): File = File(rootDir, "$bookId.${format.extension}")

    fun tempFileFor(bookId: Int, format: KoreaderFormat): File = File(rootDir, "$bookId.${format.extension}.tmp")

    /** The format of the shared file of [bookId]; null when there is none, or only a damaged one. */
    fun validFormatOf(bookId: Int): KoreaderFormat? =
        KoreaderFormat.entries.firstOrNull { hasFormat(fileFor(bookId, it), it) }

    fun delete(bookId: Int) = KoreaderFormat.entries.forEach { delete(bookId, it) }

    private fun delete(bookId: Int, format: KoreaderFormat) {
        fileFor(bookId, format).delete()
        tempFileFor(bookId, format).delete()
    }

    /**
     * Ensures the file of [bookId] exists via [writer], writing into a `.tmp` file first and renaming atomically
     * only after [writer] wrote a file that starts like one of [format].
     */
    @Throws(IOException::class)
    fun ensureDownloaded(bookId: Int, format: KoreaderFormat, writer: (tempFile: File) -> Unit): File {
        val target = fileFor(bookId, format)
        if (hasFormat(target, format)) return target
        if (target.exists()) delete(bookId, format)
        if (!rootDir.exists() && !rootDir.mkdirs()) {
            throw IOException("无法创建共享目录：${rootDir.absolutePath}")
        }
        val temp = tempFileFor(bookId, format)
        if (temp.exists()) temp.delete()
        try {
            writer(temp)
            if (!hasFormat(temp, format)) {
                throw IOException("下载的文件不是有效 ${format.name}")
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

    /** Ids of the books that have a shared file. */
    fun bookIds(): List<Int> = rootDir.list().orEmpty()
        .mapNotNull { BOOK_FILE_NAME.matchEntire(it)?.groupValues?.get(1)?.toIntOrNull() }
        .distinct()

    /** `<bookId>.sdr` is the folder in which KOReader keeps its settings for `<bookId>.<format>`. */
    private fun bookInfoFileFor(bookId: Int) = File(File(rootDir, "$bookId.sdr"), BOOK_INFO_FILE)

    fun hasBookInfo(bookId: Int): Boolean = bookInfoFileFor(bookId).isFile

    @Throws(IOException::class)
    fun saveBookInfo(bookId: Int, info: KoreaderBookInfo) {
        val target = bookInfoFileFor(bookId)
        val folder = target.parentFile ?: throw IOException("无效路径：$target")
        if (!folder.isDirectory && !folder.mkdirs()) throw IOException("无法创建目录：$folder")
        val temp = File(folder, "$BOOK_INFO_FILE.tmp")
        temp.writeText(info.toLua())
        if (!temp.renameTo(target)) {
            temp.delete()
            throw IOException("无法写入文件：$target")
        }
    }

    private fun hasFormat(file: File, format: KoreaderFormat): Boolean {
        if (!file.isFile) return false
        return try {
            val header = ByteArray(format.headerSize)
            val readCount = file.inputStream().use { it.read(header) }
            readCount > 0 && format.matches(header.copyOf(readCount))
        } catch (_: IOException) {
            false
        }
    }
}

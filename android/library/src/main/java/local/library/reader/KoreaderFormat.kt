package local.library.reader

private const val PDF_MAGIC = "%PDF-"
private const val ZIP_MAGIC = "PK\u0003\u0004"

/** A PDF may have other bytes in front of its header, an EPUB (a ZIP file) may not. */
private const val PDF_HEADER_SCAN_BYTES = 1024

/** The book formats of the library that KOReader is offered, with what is needed to check and open such a file. */
enum class KoreaderFormat(val extension: String, val mimeType: String, private val magic: String, val headerSize: Int) {
    PDF("pdf", "application/pdf", PDF_MAGIC, PDF_HEADER_SCAN_BYTES),
    EPUB("epub", "application/epub+zip", ZIP_MAGIC, ZIP_MAGIC.length);

    /** Whether [header], the first [headerSize] bytes of a file, is that of a file of this format. */
    fun matches(header: ByteArray): Boolean = String(header, Charsets.ISO_8859_1).contains(magic)

    companion object {
        /** [name] is the `primary_format` of the server; null for formats KOReader is not offered. */
        fun of(name: String): KoreaderFormat? = entries.firstOrNull { it.extension == name.lowercase() }
    }
}

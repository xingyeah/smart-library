package local.library.reader

import java.io.File
import java.io.IOException
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class KoreaderBookStoreTest {

    @get:Rule
    val tempFolder = TemporaryFolder()

    @Test
    fun ensureDownloaded_writesAtomicallyAndCleansTempFile() {
        val dir = tempFolder.newFolder("shared")
        val store = KoreaderBookStore(dir)
        val payload = "%PDF-1.4\nhello world\n".toByteArray()

        val result = store.ensureDownloaded(42, KoreaderFormat.PDF) { tmp -> tmp.writeBytes(payload) }

        assertEquals(File(dir, "42.pdf"), result)
        assertTrue(result.isFile)
        assertArrayEquals(payload, result.readBytes())
        assertFalse(store.tempFileFor(42, KoreaderFormat.PDF).exists())
    }

    @Test
    fun ensureDownloaded_deletesTempAndLeavesNoTargetOnFailure() {
        val dir = tempFolder.newFolder("shared")
        val store = KoreaderBookStore(dir)

        val failed = runCatching {
            store.ensureDownloaded(7, KoreaderFormat.PDF) { tmp ->
                tmp.writeBytes("partial".toByteArray())
                throw IOException("truncated")
            }
        }.exceptionOrNull()

        assertTrue(failed is IOException)
        assertFalse(store.fileFor(7, KoreaderFormat.PDF).exists())
        assertFalse(store.tempFileFor(7, KoreaderFormat.PDF).exists())
    }

    @Test
    fun ensureDownloaded_reusesExistingValidPdfWithoutRedownloading() {
        val dir = tempFolder.newFolder("shared")
        val store = KoreaderBookStore(dir)
        val payload = "%PDF-1.7\ncached-pdf"
        val existing = store.fileFor(99, KoreaderFormat.PDF).apply { writeBytes(payload.toByteArray()) }
        var called = false

        val result = store.ensureDownloaded(99, KoreaderFormat.PDF) {
            called = true
        }

        assertFalse(called)
        assertEquals(existing, result)
        assertEquals(payload, result.readText())
    }

    @Test
    fun ensureDownloaded_replacesCorruptTargetAndPreservesSdrSidecar() {
        val dir = tempFolder.newFolder("shared")
        val store = KoreaderBookStore(dir)
        store.fileFor(12, KoreaderFormat.PDF).writeBytes("corrupt-non-pdf".toByteArray())
        val sdrDir = File(dir, "12.sdr").apply { mkdirs() }
        val sdrMeta = File(sdrDir, "metadata.pdf.lua").apply { writeText("return {}") }
        val freshPdf = "%PDF-1.5\nfresh".toByteArray()

        val result = store.ensureDownloaded(12, KoreaderFormat.PDF) { tmp -> tmp.writeBytes(freshPdf) }

        assertArrayEquals(freshPdf, result.readBytes())
        assertTrue(sdrMeta.isFile)
    }

    @Test
    fun ensureDownloaded_rejectsPayloadWithoutPdfHeader() {
        val dir = tempFolder.newFolder("shared")
        val store = KoreaderBookStore(dir)

        val failed = runCatching {
            store.ensureDownloaded(18, KoreaderFormat.PDF) { tmp -> tmp.writeBytes("<html>502 Bad Gateway</html>".toByteArray()) }
        }.exceptionOrNull()

        assertTrue(failed is IOException)
        assertFalse(store.fileFor(18, KoreaderFormat.PDF).exists())
        assertFalse(store.tempFileFor(18, KoreaderFormat.PDF).exists())
    }

    @Test
    fun deleteCorrupt_removesTargetAndTempFiles() {
        val dir = tempFolder.newFolder("shared")
        val store = KoreaderBookStore(dir)
        store.fileFor(5, KoreaderFormat.PDF).writeBytes("bad".toByteArray())
        store.tempFileFor(5, KoreaderFormat.PDF).writeBytes("tmp".toByteArray())

        store.delete(5)

        assertFalse(store.fileFor(5, KoreaderFormat.PDF).exists())
        assertFalse(store.tempFileFor(5, KoreaderFormat.PDF).exists())
    }

    @Test
    fun ensureDownloaded_acceptsEpubOnlyWithZipHeader() {
        val dir = tempFolder.newFolder("shared")
        val store = KoreaderBookStore(dir)

        val failed = runCatching {
            store.ensureDownloaded(8, KoreaderFormat.EPUB) { tmp -> tmp.writeText("<html>PK\u0003\u0004 error page</html>") }
        }.exceptionOrNull()
        assertTrue(failed is IOException)
        assertNull(store.validFormatOf(8))

        store.ensureDownloaded(8, KoreaderFormat.EPUB) { tmp -> tmp.writeText("PK\u0003\u0004mimetype") }
        assertEquals(KoreaderFormat.EPUB, store.validFormatOf(8))
        assertEquals(listOf("8.epub"), dir.list()?.toList())
    }

    @Test
    fun delete_removesEveryFormatButKeepsKoreaderSettings() {
        val dir = tempFolder.newFolder("shared")
        val store = KoreaderBookStore(dir)
        File(dir, "8.epub").writeText("PK\u0003\u0004")
        File(dir, "8.pdf").writeText("%PDF-1.4")
        store.saveBookInfo(8, KoreaderBookInfo("书", emptyList()))
        assertEquals(listOf(8), store.bookIds())

        store.delete(8)

        assertEquals(listOf("8.sdr"), dir.list()?.toList())
    }

    @Test
    fun of_knowsServerFormatNames() {
        assertEquals(KoreaderFormat.EPUB, KoreaderFormat.of("EPUB"))
        assertNull(KoreaderFormat.of("azw3"))
        assertNull(KoreaderFormat.of(""))
    }
}

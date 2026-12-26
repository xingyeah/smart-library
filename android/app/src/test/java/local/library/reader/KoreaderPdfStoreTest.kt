package local.library.reader

import java.io.File
import java.io.IOException
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class KoreaderPdfStoreTest {

    @get:Rule
    val tempFolder = TemporaryFolder()

    @Test
    fun ensureDownloaded_writesAtomicallyAndCleansTempFile() {
        val dir = tempFolder.newFolder("shared")
        val store = KoreaderPdfStore(dir)
        val payload = "%PDF-1.4\nhello world\n".toByteArray()

        val result = store.ensureDownloaded(42) { tmp -> tmp.writeBytes(payload) }

        assertEquals(File(dir, "42.pdf"), result)
        assertTrue(result.isFile)
        assertArrayEquals(payload, result.readBytes())
        assertFalse(store.tempFileFor(42).exists())
    }

    @Test
    fun ensureDownloaded_deletesTempAndLeavesNoTargetOnFailure() {
        val dir = tempFolder.newFolder("shared")
        val store = KoreaderPdfStore(dir)

        val failed = runCatching {
            store.ensureDownloaded(7) { tmp ->
                tmp.writeBytes("partial".toByteArray())
                throw IOException("truncated")
            }
        }.exceptionOrNull()

        assertTrue(failed is IOException)
        assertFalse(store.fileFor(7).exists())
        assertFalse(store.tempFileFor(7).exists())
    }

    @Test
    fun ensureDownloaded_reusesExistingValidPdfWithoutRedownloading() {
        val dir = tempFolder.newFolder("shared")
        val store = KoreaderPdfStore(dir)
        val payload = "%PDF-1.7\ncached-pdf"
        val existing = store.fileFor(99).apply { writeBytes(payload.toByteArray()) }
        var called = false

        val result = store.ensureDownloaded(99) {
            called = true
        }

        assertFalse(called)
        assertEquals(existing, result)
        assertEquals(payload, result.readText())
    }

    @Test
    fun ensureDownloaded_replacesCorruptTargetAndPreservesSdrSidecar() {
        val dir = tempFolder.newFolder("shared")
        val store = KoreaderPdfStore(dir)
        store.fileFor(12).writeBytes("corrupt-non-pdf".toByteArray())
        val sdrDir = File(dir, "12.sdr").apply { mkdirs() }
        val sdrMeta = File(sdrDir, "metadata.pdf.lua").apply { writeText("return {}") }
        val freshPdf = "%PDF-1.5\nfresh".toByteArray()

        val result = store.ensureDownloaded(12) { tmp -> tmp.writeBytes(freshPdf) }

        assertArrayEquals(freshPdf, result.readBytes())
        assertTrue(sdrMeta.isFile)
    }

    @Test
    fun ensureDownloaded_rejectsPayloadWithoutPdfHeader() {
        val dir = tempFolder.newFolder("shared")
        val store = KoreaderPdfStore(dir)

        val failed = runCatching {
            store.ensureDownloaded(18) { tmp -> tmp.writeBytes("<html>502 Bad Gateway</html>".toByteArray()) }
        }.exceptionOrNull()

        assertTrue(failed is IOException)
        assertFalse(store.fileFor(18).exists())
        assertFalse(store.tempFileFor(18).exists())
    }

    @Test
    fun deleteCorrupt_removesTargetAndTempFiles() {
        val dir = tempFolder.newFolder("shared")
        val store = KoreaderPdfStore(dir)
        store.fileFor(5).writeBytes("bad".toByteArray())
        store.tempFileFor(5).writeBytes("tmp".toByteArray())

        store.deleteCorrupt(5)

        assertFalse(store.fileFor(5).exists())
        assertFalse(store.tempFileFor(5).exists())
    }
}

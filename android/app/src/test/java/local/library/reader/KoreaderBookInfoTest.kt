package local.library.reader

import java.io.File
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class KoreaderBookInfoTest {

    @get:Rule
    val tempFolder = TemporaryFolder()

    @Test
    fun fromDetail_readsTitleAndSplitAuthors() {
        val detail = JSONObject("""{"title":" 线性代数 ","author":"A;B","authors":[{"name":"A"},{"name":""},{"name":"B"}]}""")

        assertEquals(KoreaderBookInfo("线性代数", listOf("A", "B")), KoreaderBookInfo.fromDetail(detail))
    }

    @Test
    fun fromDetail_isNullWithoutTitle() {
        assertNull(KoreaderBookInfo.fromDetail(JSONObject("""{"error":"Book not found"}""")))
    }

    @Test
    fun toLua_putsOneAuthorPerLine() {
        val lua = KoreaderBookInfo("书", listOf("甲", "乙")).toLua()

        assertTrue(lua.contains("""["title"] = "书""""))
        assertTrue(lua.contains("""["authors"] = "甲\010乙""""))
        assertTrue(lua.contains("""["doc_props"] = {}"""))
    }

    @Test
    fun toLua_keepsServerTextInsideTheString() {
        val lua = KoreaderBookInfo("a\"] = 1, os.exit() --\\\n1", emptyList()).toLua()

        assertTrue(lua.contains("""["title"] = "a\"] = 1, os.exit() --\\\0101","""))
        assertFalse(lua.contains("authors"))
    }

    @Test
    fun saveBookInfo_writesNextToTheBookAndListsBooks() {
        val dir = tempFolder.newFolder("shared")
        val store = KoreaderBookStore(dir)
        File(dir, "42.pdf").writeText("%PDF-1.4")
        File(dir, "43.epub").writeText("PK")
        File(dir, "7.pdf.tmp").writeText("partial")
        File(dir, "notes.pdf").writeText("%PDF-1.4")

        assertEquals(setOf(42, 43), store.bookIds().toSet())
        assertFalse(store.hasBookInfo(42))
        store.saveBookInfo(42, KoreaderBookInfo("书", emptyList()))

        assertTrue(store.hasBookInfo(42))
        assertEquals(listOf("custom_metadata.lua"), File(dir, "42.sdr").list()?.toList())
    }
}

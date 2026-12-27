package local.library.reader

import org.json.JSONObject

/**
 * The title and authors KOReader shows for a book. It reads them from `custom_metadata.lua` in the folder of its
 * settings for the book, where they take precedence over what the book says about itself.
 */
data class KoreaderBookInfo(val title: String, val authors: List<String>) {

    /** KOReader runs this file as a script, so everything that comes from the server has to be quoted. */
    fun toLua(): String = buildString {
        append("return {\n    [\"custom_props\"] = {\n")
        append("        [\"title\"] = ${quote(title)},\n")
        // KOReader expects one author per line
        if (authors.isNotEmpty()) append("        [\"authors\"] = ${quote(authors.joinToString("\n"))},\n")
        // The properties of the book itself; KOReader fails to reset a title when the table is missing
        append("    },\n    [\"doc_props\"] = {},\n}\n")
    }

    companion object {
        private const val FIRST_PRINTABLE = ' '

        /** Reads the answer of `/api/books/<id>`; null when it names no title. */
        fun fromDetail(detail: JSONObject): KoreaderBookInfo? {
            val title = detail.optString("title").trim()
            if (title.isEmpty()) return null
            val people = detail.optJSONArray("authors")
            val names = (0 until (people?.length() ?: 0)).map { people?.optJSONObject(it)?.optString("name").orEmpty().trim() }
            return KoreaderBookInfo(title, names.filter { it.isNotEmpty() })
        }

        private fun quote(text: String): String = buildString {
            append('"')
            for (char in text) {
                when {
                    char == '"' || char == '\\' -> append('\\').append(char)
                    // Three digits, so that a digit that follows is not taken for a part of the code
                    char < FIRST_PRINTABLE -> append("\\%03d".format(char.code))
                    else -> append(char)
                }
            }
            append('"')
        }
    }
}

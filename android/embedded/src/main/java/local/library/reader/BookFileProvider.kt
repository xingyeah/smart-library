package local.library.reader

import androidx.core.content.FileProvider

/** A class of its own, because KOReader's manifest already declares a plain [FileProvider]. */
class BookFileProvider : FileProvider()

package dev.xefm.pocket

import android.content.ContentProvider
import android.content.ContentValues
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.provider.OpenableColumns
import android.webkit.MimeTypeMap
import java.io.File

/**
 * Hands files to other apps (open_url on a path): content://AUTHORITY/<path>.
 * The minimum FileProvider does - open, type, name and size - without a
 * library; access is granted per intent (FLAG_GRANT_*_URI_PERMISSION).
 */
class PocketProvider : ContentProvider() {
    companion object {
        fun authority(pkg: String) = "$pkg.files"
        fun uriFor(pkg: String, path: String): Uri =
            Uri.Builder().scheme("content").authority(authority(pkg)).path(path).build()
        fun mimeOf(path: String): String {
            val ext = MimeTypeMap.getFileExtensionFromUrl(Uri.encode(File(path).name)).lowercase()
            return MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext) ?: "application/octet-stream"
        }
    }

    override fun onCreate() = true
    private fun file(uri: Uri) = File(uri.path ?: "/")
    override fun getType(uri: Uri) = mimeOf(uri.path ?: "")

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor =
        ParcelFileDescriptor.open(file(uri), ParcelFileDescriptor.parseMode(mode))

    override fun query(uri: Uri, projection: Array<out String>?, selection: String?,
                       selectionArgs: Array<out String>?, sortOrder: String?): Cursor {
        val f = file(uri)
        val cols = projection ?: arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE)
        return MatrixCursor(cols, 1).apply {
            addRow(cols.map { if (it == OpenableColumns.SIZE) f.length() else f.name }.toTypedArray())
        }
    }

    override fun insert(uri: Uri, values: ContentValues?): Uri? = null
    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?) = 0
    override fun update(uri: Uri, values: ContentValues?, selection: String?,
                        selectionArgs: Array<out String>?) = 0
}

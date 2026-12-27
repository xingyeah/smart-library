package local.library.reader

import android.content.Context

private const val PREFS_NAME = "remoteAccess"
private const val ENABLED_KEY = "enabled"
private const val LOGGED_IN_KEY = "loggedIn"

/** Kept on the device: a phone with the Tailscale app does not need the built-in tunnel. */
class RemoteAccessSettings(context: Context) : RemoteAccessMemory {
    private val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    override var isEnabled: Boolean
        get() = prefs.getBoolean(ENABLED_KEY, false)
        set(value) = prefs.edit().putBoolean(ENABLED_KEY, value).apply()

    override var isLoggedIn: Boolean
        get() = prefs.getBoolean(LOGGED_IN_KEY, false)
        set(value) = prefs.edit().putBoolean(LOGGED_IN_KEY, value).apply()
}

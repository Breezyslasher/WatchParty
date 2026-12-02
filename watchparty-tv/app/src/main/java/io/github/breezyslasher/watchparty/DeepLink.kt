package io.github.breezyslasher.watchparty

import java.net.URI
import java.net.URLDecoder

/**
 * Links that open Watch Party, from a web page or another app:
 *
 *  - watchparty://join?relay=<address>&room=<code>[&name=<name>] — an
 *    invite (the relay's /join/<code> page links here, and Kodi shows it):
 *    fills in Join a room, and you press Join. Never joins by itself, so a
 *    link on someone's page can't put this device in their room.
 *  - watchparty://watch?link=<https link> — a title: shows it in Browse
 *    with Start for everyone (the same as pasting the link).
 *  - Android's Share menu (text with a link in it, as streaming apps and
 *    browsers share): the same as watch.
 *
 * Pure Kotlin, for unit tests; MainActivity acts on what this returns.
 */
object DeepLink {

    sealed class Action {
        data class Join(val relay: String, val room: String, val name: String?) : Action()
        data class Watch(val link: String) : Action()
    }

    private val ROOM = Regex("^[A-Z0-9]{3,12}$")
    private val URL_IN_TEXT = Regex("https?://[^\\s<>\"']+")

    /** A watchparty:// link's action, or null if it isn't one we take. */
    fun parse(uri: String?): Action? {
        if (uri.isNullOrBlank()) return null
        val u = try { URI(uri.trim()) } catch (e: Exception) { return null }
        if (!u.scheme.equals("watchparty", ignoreCase = true)) return null
        val args = query(u.rawQuery)
        // watchparty://join?… (host "join"), or watchparty:join?… / watchparty:///join?…
        val what = (u.host ?: u.path?.trim('/')?.substringBefore('/') ?: u.schemeSpecificPart.substringBefore('?'))
            .lowercase()
        return when (what) {
            "join" -> {
                // the code may also come as the path: watchparty://join/ROOM?relay=…
                val room = (args["room"] ?: u.path?.trim('/')?.takeIf { it.isNotEmpty() && u.host != null })
                    ?.trim()?.uppercase() ?: return null
                val relay = args["relay"]?.trim() ?: return null
                if (!ROOM.matches(room) || !validRelay(relay)) return null
                Action.Join(relay, room, args["name"]?.trim()?.take(64)?.takeIf { it.isNotEmpty() })
            }
            "watch" -> args["link"]?.trim()?.takeIf { it.startsWith("https://") || it.startsWith("http://") }
                ?.let { Action.Watch(it) }
            else -> null
        }
    }

    /** What a share into Watch Party asks for: the first web link in the text. */
    fun fromSharedText(text: String?): Action? =
        text?.let { URL_IN_TEXT.find(it)?.value?.trimEnd('.', ',', ')', ']') }?.let { Action.Watch(it) }

    /** A relay address as the Join form takes it: host[:port], or an http(s) URL. */
    private fun validRelay(relay: String): Boolean {
        if (relay.length > 200 || relay.any { it.isWhitespace() }) return false
        val withScheme = if (relay.startsWith("http://") || relay.startsWith("https://")) relay else "http://$relay"
        val u = try { URI(withScheme) } catch (e: Exception) { return false }
        return !u.host.isNullOrEmpty() && u.userInfo == null
    }

    private fun query(raw: String?): Map<String, String> {
        if (raw.isNullOrEmpty()) return emptyMap()
        val out = HashMap<String, String>()
        for (pair in raw.split('&')) {
            val at = pair.indexOf('=')
            if (at <= 0) continue
            try {
                out[URLDecoder.decode(pair.substring(0, at), "UTF-8")] = URLDecoder.decode(pair.substring(at + 1), "UTF-8")
            } catch (e: IllegalArgumentException) {
                // a malformed escape: skip that argument
            }
        }
        return out
    }
}

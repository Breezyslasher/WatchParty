package io.github.breezyslasher.watchparty

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class DeepLinkTest {

    @Test fun invites() {
        assertEquals(DeepLink.Action.Join("relay.example.com", "MOVIE7", null),
            DeepLink.parse("watchparty://join?relay=relay.example.com&room=movie7"))
        assertEquals(DeepLink.Action.Join("https://relay.example.com", "AB12CD", "Living room"),
            DeepLink.parse("watchparty://join?relay=https%3A%2F%2Frelay.example.com&room=AB12CD&name=Living%20room"))
        assertEquals(DeepLink.Action.Join("192.168.1.5:8765", "AB12CD", null),
            DeepLink.parse("watchparty://join/AB12CD?relay=192.168.1.5:8765"))
        assertEquals(DeepLink.Action.Join("192.168.1.5:8765", "AB12CD", null),
            DeepLink.parse("WatchParty://JOIN?relay=192.168.1.5:8765&room=AB12CD"))
    }

    @Test fun badInvitesAreIgnored() {
        for (link in listOf(
            "watchparty://join?room=AB12CD",                          // no relay
            "watchparty://join?relay=relay.example.com",              // no room
            "watchparty://join?relay=relay.example.com&room=A",       // too short
            "watchparty://join?relay=relay.example.com&room=AB-12",   // not a code
            "watchparty://join?relay=bad%20host&room=AB12CD",
            "watchparty://join?relay=https://user:pw@evil.example&room=AB12CD",
            "https://relay.example.com/join/AB12CD",                  // not our scheme
            "watchparty://other?x=1", "", null,
        )) assertNull(link, DeepLink.parse(link))
    }

    @Test fun titles() {
        assertEquals(DeepLink.Action.Watch("https://www.netflix.com/watch/80057281"),
            DeepLink.parse("watchparty://watch?link=https%3A%2F%2Fwww.netflix.com%2Fwatch%2F80057281"))
        assertNull(DeepLink.parse("watchparty://watch?link=javascript:alert(1)"))
        assertNull(DeepLink.parse("watchparty://watch"))
    }

    @Test fun sharedText() {
        // as streaming apps share: a sentence with the link at the end
        assertEquals(DeepLink.Action.Watch("https://www.disneyplus.com/play/f51dce23-7d8f-490a-9f0c-be1b5432c2a9"),
            DeepLink.fromSharedText("Watch Thunderbolts* on Disney+: https://www.disneyplus.com/play/f51dce23-7d8f-490a-9f0c-be1b5432c2a9."))
        assertEquals(DeepLink.Action.Watch("https://www.netflix.com/title/80057281"),
            DeepLink.fromSharedText("https://www.netflix.com/title/80057281"))
        assertNull(DeepLink.fromSharedText("no link here"))
        assertNull(DeepLink.fromSharedText(null))
    }
}

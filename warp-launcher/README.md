# Warp

Fleet-native Android launcher for Riley's Pixel. Replaces Boner
(Dec 20, 2026): seamless extension of the fleet, not a generic launcher.

- Live fleet theme: accent/glass/radius polled from Platform settings
  (via Loom `/api/platform-settings`), cached in plain prefs.
- Home glance: next Loom calendar event + open Loom tasks (CalDAV,
  app password baked at build time from `LAUNCHER_LOOM_APP_PASSWORD`),
  now playing via media sessions (needs notification access grant).
- Fleet apps row: Calendar, Tasks, Inbox, Loom, Weave, Reel, Photos,
  Forge, Recipes, Goals, Platform — launches installed PWA when
  present, else the web app.
- Swipe up / search pill: app drawer with instant search.
  Long-press an app to pin it to the dock (max 4, plain prefs).
- Swipe down: notifications.
- Signed with the stable launcher keystore (`~/.gradle/gradle.properties`).

Build: `LAUNCHER_LOOM_APP_PASSWORD=... ./gradlew assembleDebug`

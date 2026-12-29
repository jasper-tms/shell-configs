---
name: youtube-apis
description: Load when using the YouTube or YouTube Music APIs, or when a YouTube API key or YouTube Music cookie fails.
---

# YouTube APIs

## Three ways in

- `youtube_data_api.py`: the official YouTube Data API v3, with an API key:
  public data only. Private and auto-generated playlists (Liked videos `LL`,
  Watch later `WL`, YouTube Music's Liked songs `LM`) return errors.
- `youtube_oauth_api.py`: the same official API, with the user's OAuth approval
  to read private data. Cannot change anything. Unlocks `LL` but never `LM`.
- `youtube_music_api.py`: YouTube's internal API, signed in with the user's
  browser cookie (no API key), for private data and for making changes. Reaches
  anything the signed-in music.youtube.com website shows, including `LM`.
  Undocumented, so its response layout can change without notice.

This skill is public, so keep it free of personal details. If the user is
Jasper, his accounts, Google Cloud project and credential locations are in
`~/repos/jasper-tms/records/backup_youtube/README.md`.

## Calling the Data API: use `youtube_data_api.py`

Never put a key in a command (no `curl ...key=$(cat ...)`): call the API
through `youtube_data_api.py` in this skill's folder, which loads the key
itself and never prints it. Standard library only, so plain `python3` runs it.

Every call must name the Google account whose key to use: `--account <email>`
(before the command), `YOUTUBE_ACCOUNT=<email>` in the environment, or
`youtube_data_api.account = '<email>'` in Python. With none, it stops with an
error.

```bash
api=~/.agents/skills/youtube-apis/youtube_data_api.py
export YOUTUBE_ACCOUNT=someone@example.com
python3 $api check-key                  # works? (shows only the last 4 chars)
python3 $api channel @SomeHandle        # or a UC... channel ID
python3 $api uploads UC... | jq -r '.[] | [.contentDetails.videoPublishedAt,
    .contentDetails.videoId, .snippet.title] | @tsv'
python3 $api videos <id> <id> ...
python3 $api playlist <playlist ID>
python3 $api comments <video ID>
python3 $api search 'some words' --channel-id UC... --published-after \
    2020-05-01T00:00:00Z --max-items 50
python3 $api request <resource> part=snippet id=... [--all-pages]  # anything
```

- All commands print JSON (raw API resources), for `jq`. Errors print the
  status and Google's reason, never the URL (it contains the key).
- Quota: `search` costs 100 units per 50 results; everything else costs 1 unit
  per 50 items. To scan a whole channel, use `uploads` (all public videos, with
  full descriptions) and filter locally, not repeated searches.
- In Python: `sys.path.insert(0, os.path.expanduser(
  '~/.agents/skills/youtube-apis'))`, `import youtube_data_api`, set
  `youtube_data_api.account`, then `youtube_data_api.channel_uploads(
  handle='@...')`, `.get_videos([...])`, `.search(...)`, `.request('resource',
  part=...)`, and so on.
- The Data API cannot read anyone's watch history, even with OAuth (removed in
  2016). For that, use a Google Takeout export.

## Reading private data: use `youtube_oauth_api.py`

```bash
oauth=~/.agents/skills/youtube-apis/youtube_oauth_api.py
export YOUTUBE_ACCOUNT=someone@example.com
python3 $oauth check             # which channel the saved approval is for
python3 $oauth subscriptions     # every subscription and exactly when it began
```

In Python, `youtube_oauth_api.request(resource, ...)` and `.paged_items(...)`
make any other read request, usually with `mine='true'`.

First-time setup, which the user does in the Google Cloud console, in a project
with the YouTube Data API v3 enabled:

1. Under Google Auth Platform, fill in Branding (each project has one OAuth
   app; publishing it needs public home page, privacy policy and terms links),
   then under Audience click Publish app. Approvals of an app left in testing
   expire after 7 days. Verification isn't needed for personal use; it only
   means Google shows a warning during approval.
2. Under Clients, create a client of type Desktop app, and save its downloaded
   JSON file as `~/.config/google-oauth/client_secret.json`.
3. Run `python3 $oauth authorize` and approve in the browser. For a computer
   with no browser, copy the approval file there afterwards.

- Each script asks for its own permission (`SCOPE`), and each approval is saved
  in its own file, named after the permission, in `~/.config/google-oauth/`.
  Agents should be denied access to that folder, so the user runs `authorize`
  and copies approval files.
- `invalid_grant` means the approval was revoked or expired: ask the user to
  run `authorize` again and replace any copies on other computers.
- For making changes, or for reading Gmail or Drive, use a separate approval
  and a separate OAuth client, and keep them off computers that don't need
  them. Any program that can read an approval file can use it without asking
  again.

## Where the credentials live

Never read or print credential files. Let scripts load them, and ask the user
to paste new values in. When a script passes a secret to a command such as
`curl`, send it through a file descriptor, like `-H @<(printf 'Cookie: %s\n'
"$cookie")`, because command arguments show up in process lists.

- Data API keys, one per Google account, as environment variables named
  `YOUTUBE_API_KEY_<account>`, read only from the environment, never from a
  file (a session started before a key was added won't see it until restarted).
  `<account>` is the email address with `@` written as `_at_` and every other
  character that is not a letter, digit or underscore written as `_` (shell
  names cannot hold `@` or `.`), so someone@example.com's key is
  `YOUTUBE_API_KEY_someone_at_example_com`. New code should read the
  environment variable the same way and name its account explicitly.
- YouTube Music cookie: `YOUTUBE_MUSIC_COOKIE="<cookie header value>"`, in the
  environment or in the file named by `YOUTUBE_MUSIC_COOKIE_FILE`.

## The Data API key

- A key's string is re-viewable any time with SHOW KEY at
  https://console.cloud.google.com/apis/credentials (pick its project).
- YouTube quota (10,000 units/day) is per project, so a personal or sandbox
  project keeps scraping away from a company's main project.
- Google Cloud API keys do not expire (unless an expiry was set at creation,
  which gives a distinct "API key expired" error). A key dies only when someone
  clicks Regenerate key or its project is deleted. Deletion kills the key
  silently a few days after a "project has been shut down" email, so search
  Gmail for that from google.com when a key dies unexpectedly.
- HTTP 400 `API_KEY_INVALID`: the string matches no active key (stale copy,
  regenerated, or project deleted). Not expiry, not quota.
- HTTP 403: the key is fine. `SERVICE_DISABLED` means the YouTube Data API v3
  isn't enabled in its project, `API_KEY_SERVICE_BLOCKED` means the key's API
  restrictions exclude it, and `quotaExceeded` resets at midnight Pacific.
- To check which key a copy holds without exposing it, compare its last 4
  characters with SHOW KEY on the console.

gcloud equivalents (on a headless machine, the user must first run
`gcloud auth login --no-launch-browser`):

```bash
# List keys (does not print key strings)
gcloud services api-keys list --project=<project> \
    --format='table(displayName,uid,createTime)'
gcloud services api-keys describe <uid> --project=<project>
# Prints the key string: tell the user to run this, don't run it yourself
gcloud services api-keys get-key-string <uid> --project=<project>

# A new key in a new project
gcloud services enable youtube.googleapis.com --project=<project>
gcloud services api-keys create --project=<project> \
    --display-name='YouTube Data API v3 key' \
    --api-target=service=youtube.googleapis.com
```

## YouTube Music's internal API

Use `youtube_music_api.py` in this skill's folder: it loads the cookie itself,
never prints it, and stops with an error when the cookie has expired. When you
work out how to do something new, add it there as a function.

```bash
music=~/.agents/skills/youtube-apis/youtube_music_api.py
python3 $music liked-songs
python3 $music subscribed-channels
python3 $music subscribed-artists
python3 $music artist-channel UC...     # the channel its subscription is on
python3 $music video-state <video ID>   # like status and playability
# These two change the user's account, so only run them when asked to:
python3 $music like <video ID>
YOUTUBE_ACCOUNT=someone@example.com python3 $music \
    add-to-playlist PL... <video ID> --before <video ID>
# The playlist with the entry IDs that edits need
YOUTUBE_ACCOUNT=someone@example.com python3 $music playlist-entries PL...
```

In Python, `youtube_music_api.request(endpoint, body)` makes any other call;
`browse_pages()` and `find_renderers()` help read the responses. How it works,
for extending or repairing it:

- Request: `POST https://music.youtube.com/youtubei/v1/browse?alt=json` with
  body `{"context":{"client":{"clientName":"WEB_REMIX","clientVersion":
  "1.<recent yyyymmdd>.01.00"}},"browseId":"<id>"}`. A playlist's browse ID is
  `VL` plus its playlist ID (only checked for Liked songs, `VLLM`). Use `VLLM`,
  not `FEmusic_liked_videos` (the Library page's Liked songs shelf), which
  returns hundreds fewer songs.
- Headers: `Cookie: <cookie>`, `Origin` and `X-Origin` set to
  `https://music.youtube.com`, `X-Goog-AuthUser: 0`, a browser `User-Agent`,
  and `Authorization: SAPISIDHASH <unix time>_<sha1 hex>`, where the SHA-1 is
  of `"<unix time> <SAPISID> https://music.youtube.com"` and SAPISID is the
  `__Secure-3PAPISID` cookie (or `SAPISID` if that's missing). For a brand
  account, the browser's requests also send `X-Goog-PageId`, which is then
  needed too.
- Signed-in check: `.responseContext.serviceTrackingParams[].params[]` has
  `logged_in` = `1`. An expired cookie still gets HTTP 200, just signed out.
- Playlist pages hold 100 items, under:

  ```
  .contents.twoColumnBrowseResultsRenderer.secondaryContents
    .sectionListRenderer.contents[0].musicPlaylistShelfRenderer.contents
  ```

  The last item is a `continuationItemRenderer`; send its
  `.continuationEndpoint.continuationCommand.token` as `"continuation"` in
  place of `browseId`. When a page has no `continuationItemRenderer`, it is the
  last. Later pages put items under
  `.onResponseReceivedActions[0].appendContinuationItemsAction.continuationItems`.
- Each song is a `musicResponsiveListItemRenderer`: video ID in
  `.playlistItemData.videoId`; title, artists, and album as the `runs` of
  `flexColumns` 0, 1, and 2 (join each column's run texts; artist runs link to
  `UC...` channel IDs). `.playlistItemData.voteSortValue` is the Unix time the
  song was liked (undocumented).
- Subscriptions: browse ID `FEmusic_library_corpus_artists` lists subscribed
  artists, 25 per page, most recently subscribed first. For every subscribed
  channel, browse `FEchannels` on `https://www.youtube.com` instead (same
  cookie; use that origin in the headers, URL and SAPISIDHASH, and client
  `WEB`, version `2.<recent yyyymmdd>.01.00`). It returned all 567 at once; the
  `continuationCommand` tokens in it are only its sort menu. Many artists have
  different channel IDs in the two lists: browse the artist's channel ID and
  read `subscribeButtonRenderer.channelId` for the channel in the other list.
  `logged_in` appears twice in `FEchannels`.
- Editing a playlist the user owns (confirmed December 2026):
  `POST /youtubei/v1/browse/edit_playlist` with `{"playlistId": "PL...",
  "actions": [...]}` (no `VL`). `{"action": "ACTION_ADD_VIDEO", "addedVideoId":
  ...}` appends and returns the new entry's `setVideoId`; then `{"action":
  "ACTION_MOVE_VIDEO_BEFORE", "setVideoId": ...,
  "movedSetVideoIdSuccessor": <setVideoId of the entry to go before>}` puts it
  in place. Success is `"status": "STATUS_SUCCEEDED"`. "Date added" becomes
  today.
- For a public or unlisted playlist, get entry IDs and positions from the Data
  API's `playlist_items`, not from YouTube Music, which swaps videos for their
  song versions (different video IDs) and hides some entries. A Data API item
  `id` is base64 of `<playlist ID>.<setVideoId>`. Read the playlist before and
  after an edit to check that nothing else changed.
- The song count the page shows can exceed what it returns (4,025 shown and
  3,983 returned in October 2026, presumably unavailable songs), and a song
  liked twice appears twice with different like times.

## Getting or refreshing the YouTube Music cookie

The user does this by hand, on any computer, then pastes the value in where the
cookie is kept (see above).

1. Prefer Firefox: Chrome can bind Google sign-in cookies to the device, so
   copied cookies can stop working soon after.
2. In a private window, sign in at music.youtube.com.
3. In DevTools, Network tab, filter for `browse`, click anything, select a
   `browse` POST request, and copy the whole `cookie` request header.
4. Close the private window without signing out (signing out cancels the
   cookies). Cookies captured this way usually last months.
5. Rerun the failed script.

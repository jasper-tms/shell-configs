---
name: youtube-apis
description: Load when using the YouTube or YouTube Music APIs, or when a YouTube API key or YouTube Music cookie fails.
---

# YouTube APIs

## Two ways in

- `youtube_data_api.py`: the official YouTube Data API v3, with an API key:
  public data only. Private and auto-generated playlists (Liked videos `LL`,
  Watch later `WL`, YouTube Music's Liked songs `LM`) return errors. OAuth
  sign-in would unlock `LL` but never `LM`.
- `youtube_music_api.py`: YouTube's internal API, signed in with Jasper's
  browser cookie (no API key), for private data and for making changes. Reaches
  anything the signed-in music.youtube.com website shows, including `LM`.
  Undocumented, so its response layout can change without notice.

## Calling the Data API: use `youtube_data_api.py`

Never put a key in a command (no `curl ...key=$(cat ...)`): call the API
through `youtube_data_api.py` in this skill's folder, which loads the key
itself and never prints it. Standard library only, so plain `python3` runs it.

Every call must name the Google account whose key to use: `--account <email>`
(before the command), `YOUTUBE_ACCOUNT=<email>` in the environment, or
`youtube_data_api.account = '<email>'` in Python. With none, it stops with an
error. The only key so far is jasper.s.phelps@gmail.com's.

```bash
api=~/.agents/skills/youtube-apis/youtube_data_api.py
export YOUTUBE_ACCOUNT=jasper.s.phelps@gmail.com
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
  2016). For that, use a Google Takeout export: the records repo keeps them in
  `google_takeout/`.

## Where the credentials live

Never read or print credential files (deny rules block `.env` anyway). Let
scripts load them, and ask Jasper to paste new values in.

- Data API keys, one per Google account, as environment variables named
  `YOUTUBE_API_KEY_<account>`, set wherever Jasper sets environment variables;
  read only from the environment, never from a file (a session started before a
  key was added won't see it until restarted). `<account>` is the email address
  with `@` written as `_at_` and every other character that is not a letter,
  digit or underscore written as `_` (shell names cannot hold `@` or `.`), so
  jasper.s.phelps@gmail.com's key is
  `YOUTUBE_API_KEY_jasper_s_phelps_at_gmail_com`. Read by
  `youtube_data_api.py`, by the records repo's `backup_youtube.sh` (account set
  at its top) and by movim/youtube-sports-video-channels. New code should read
  the environment variable the same way and name its account explicitly.
- movim/youtube-sports-video-channels reads the same variable: its account is
  `YOUTUBE_ACCOUNT` in `yt_channels/api.py`. Test it with `python
  scripts/check_credentials.py`, which never prints the key;
  `--show-key-suffix` prints its first and last 4 characters.
- YouTube Music cookie: records repo, `backup_youtube/.env`, as
  `YOUTUBE_MUSIC_COOKIE="<cookie header value>"`.

## The Data API key

- Google Cloud project `jasper-phelps` (Jasper's personal project, under
  jasper.s.phelps@gmail.com), key named "YouTube Data API v3 key". Its string
  is re-viewable any time with SHOW KEY at
  https://console.cloud.google.com/apis/credentials?project=jasper-phelps
- It sits in the personal project, not the company `movim-ai` one, because
  YouTube quota (10,000 units/day) is per project and scraping flags should
  land on a sandbox. If teammates ever need to manage it, move it: create a key
  in the new project, enable the API there, swap the copies listed above.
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

gcloud equivalents (on a headless machine, Jasper must first run
`gcloud auth login --no-launch-browser`):

```bash
# List keys (does not print key strings)
gcloud services api-keys list --project=jasper-phelps \
    --format='table(displayName,uid,createTime)'
gcloud services api-keys describe <uid> --project=jasper-phelps
# Prints the key string: tell Jasper to run this, don't run it yourself
gcloud services api-keys get-key-string <uid> --project=jasper-phelps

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
# These two change Jasper's account, so only run them when asked to:
python3 $music like <video ID>
YOUTUBE_ACCOUNT=jasper.s.phelps@gmail.com python3 $music \
    add-to-playlist PL... <video ID> --before <video ID>
# The playlist with the entry IDs that edits need
YOUTUBE_ACCOUNT=jasper.s.phelps@gmail.com python3 $music playlist-entries PL...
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
- Editing a playlist Jasper owns (confirmed December 2026):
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

Jasper does this by hand, on any computer, then pastes the value into the
`.env` above.

1. Prefer Firefox: Chrome can bind Google sign-in cookies to the device, so
   copied cookies can stop working soon after.
2. In a private window, sign in at music.youtube.com.
3. In DevTools, Network tab, filter for `browse`, click anything, select a
   `browse` POST request, and copy the whole `cookie` request header.
4. Close the private window without signing out (signing out cancels the
   cookies). Cookies captured this way usually last months.
5. Rerun the failed script. For the records backup, run `./backup_youtube.sh`
   from its folder; it skips playlists whose CSV for today already exists.

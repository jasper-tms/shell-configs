#!/usr/bin/env python3
"""
Do things on YouTube and YouTube Music that need you to be signed in.

This uses the undocumented internal API behind music.youtube.com and
www.youtube.com, signed in with browser cookies. Its layout can change without
notice. For public data, use youtube_data_api.py instead.

The cookie comes from the YOUTUBE_MUSIC_COOKIE environment variable, or else
from the file named by the YOUTUBE_MUSIC_COOKIE_FILE environment variable, which
holds a line like YOUTUBE_MUSIC_COOKIE="...". It is never printed, returned, or
included in error messages.

Use as a module:

    import sys, os
    sys.path.insert(0, os.path.expanduser('~/.agents/skills/youtube-apis'))
    import youtube_music_api
    songs = youtube_music_api.liked_songs()

or from the command line (prints JSON; run with --help for help):

    python3 ~/.agents/skills/youtube-apis/youtube_music_api.py liked-songs

`add_to_playlist()` and `like_song()` change the signed-in account. Agents:
only use them when the user asked for that change.

Only the Python standard library is used.
"""

import argparse
import base64
import datetime
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Iterator, Optional

import youtube_data_api

COOKIE_VARIABLE = 'YOUTUBE_MUSIC_COOKIE'
# The fallback is where Jasper keeps his; anyone else should set the variable
COOKIE_FILE = os.path.expanduser(os.environ.get(
    'YOUTUBE_MUSIC_COOKIE_FILE', '~/repos/jasper-tms/records/backup_youtube/.env'))
# For each website: its address, and the client its own pages identify as
SITES = {
    'music': ('https://music.youtube.com',
              {'clientName': 'WEB_REMIX', 'clientVersion': '1.20261020.01.00', 'hl': 'en'}),
    'youtube': ('https://www.youtube.com',
                {'clientName': 'WEB', 'clientVersion': '2.20261020.01.00', 'hl': 'en'}),
}


class YouTubeMusicError(Exception):
    """
    A failed request or an unexpected response. Never contains the cookie.
    """


def load_cookie() -> str:
    """
    Return the browser cookie. For internal use: never print it or return it
    to a caller who would display it.
    """
    cookie = os.environ.get(COOKIE_VARIABLE, '')
    if not cookie and os.path.exists(COOKIE_FILE):
        with open(COOKIE_FILE) as file:
            match = re.search(rf'^{COOKIE_VARIABLE}="?([^"\n]*)"?$', file.read(), re.MULTILINE)
        cookie = match.group(1) if match else ''
    if not cookie:
        raise YouTubeMusicError(f'No cookie: {COOKIE_VARIABLE} is not set in the'
                                f' environment or in {COOKIE_FILE}')
    return cookie


def request(endpoint: str, body: dict, site: str = 'music') -> dict:
    """
    Make one signed-in request and return the parsed response.

    Parameters
    ----------
    endpoint : str
        The path after /youtubei/v1/, such as 'browse', 'search', 'next',
        'player', 'like/like' or 'browse/edit_playlist'.
    body : dict
        The request body, without its 'context'.
    site : 'music' or 'youtube'
        Which website to ask.

    Returns
    -------
    dict
        The response. An expired cookie still gets a response, but a signed
        out one, which raises an error here.
    """
    origin, client = SITES[site]
    cookie = load_cookie()
    sapisid = (re.search(r'(?:^|; *)__Secure-3PAPISID=([^;]+)', cookie)
               or re.search(r'(?:^|; *)SAPISID=([^;]+)', cookie))
    if not sapisid:
        raise YouTubeMusicError('The cookie has no SAPISID part; copy a fresh one')
    timestamp = str(int(time.time()))
    signature = hashlib.sha1(f'{timestamp} {sapisid.group(1)} {origin}'.encode()).hexdigest()
    http_request = urllib.request.Request(
        f'{origin}/youtubei/v1/{endpoint}?alt=json&prettyPrint=false',
        data=json.dumps({'context': {'client': client}, **body}).encode(),
        headers={'Content-Type': 'application/json',
                 'Origin': origin,
                 'X-Origin': origin,
                 'X-Goog-AuthUser': '0',
                 'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64; rv:130.0) Gecko/20100101 Firefox/130.0',
                 'Cookie': cookie,
                 'Authorization': f'SAPISIDHASH {timestamp}_{signature}'})
    try:
        with urllib.request.urlopen(http_request, timeout=60) as http_response:
            response = json.load(http_response)
    except urllib.error.HTTPError as error:
        raise YouTubeMusicError(f'{endpoint}: HTTP {error.code} {error.reason}') from None
    except urllib.error.URLError as error:
        raise YouTubeMusicError(f'{endpoint}: network error: {error.reason}') from None
    signed_in = {parameter['value']
                 for service in response.get('responseContext', {}).get('serviceTrackingParams', [])
                 for parameter in service.get('params', []) if parameter.get('key') == 'logged_in'}
    if signed_in == {'0'}:
        raise YouTubeMusicError(f'{endpoint}: signed out. The cookie has probably'
                                ' expired; see SKILL.md for how to refresh it')
    return response


def find_renderers(node, name: str) -> Iterator:
    """
    Yield every object stored under the key `name` anywhere in a response, in
    document order.
    """
    if isinstance(node, dict):
        if name in node:
            yield node[name]
        for value in node.values():
            yield from find_renderers(value, name)
    elif isinstance(node, list):
        for value in node:
            yield from find_renderers(value, name)


def browse_pages(browse_id: str, site: str = 'music') -> Iterator[dict]:
    """
    Yield each page of a list, following whichever of the two kinds of
    continuation it uses. Playlists use `continuationItemRenderer`; library
    pages use `nextContinuationData`.
    """
    body = {'browseId': browse_id}
    seen_tokens = set()
    while True:
        page = request('browse', body, site)
        yield page
        tokens = [command['token'] for item in find_renderers(page, 'continuationItemRenderer')
                  for command in find_renderers(item, 'continuationCommand')]
        if not browse_id.startswith('VL'):
            tokens += [data['continuation'] for data in find_renderers(page, 'nextContinuationData')]
        if not tokens or tokens[0] in seen_tokens:
            return
        seen_tokens.add(tokens[0])
        body = {'continuation': tokens[0]}


def column_runs(item: dict, index: int) -> list:
    """
    Return the text runs of one column of a `musicResponsiveListItemRenderer`.
    """
    columns = item.get('flexColumns', [])
    if index >= len(columns):
        return []
    return columns[index]['musicResponsiveListItemFlexColumnRenderer']['text'].get('runs', [])


def liked_songs() -> list[dict]:
    """
    Return YouTube Music's Liked songs, most recently liked first.

    `liked_video_id` is the video that the like is attached to. It differs
    from `video_id` when a re-upload replaced the song that was liked.
    """
    songs = []
    for page in browse_pages('VLLM'):
        for item in find_renderers(page, 'musicResponsiveListItemRenderer'):
            data = item.get('playlistItemData', {})
            if len(item.get('flexColumns', [])) < 2:
                continue
            liked_at = data.get('voteSortValue')
            like_button = next(find_renderers(item.get('menu', {}), 'likeButtonRenderer'), {})
            songs.append({
                'video_id': data.get('videoId'),
                'title': ''.join(run['text'] for run in column_runs(item, 0)),
                'artist': ''.join(run['text'] for run in column_runs(item, 1)),
                'liked_at': liked_at and datetime.datetime.fromtimestamp(
                    int(liked_at), datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                'liked_video_id': like_button.get('target', {}).get('videoId')})
    return songs


def subscribed_channels() -> list[dict]:
    """
    Return every subscribed channel, music artists included, sorted by name.
    """
    channels = []
    for page in browse_pages('FEchannels', site='youtube'):
        for item in find_renderers(page, 'channelRenderer'):
            # This field holds the handle, despite its name
            handle = item.get('subscriberCountText', {}).get('simpleText', '')
            channels.append({'channel_id': item['channelId'],
                             'name': item['title']['simpleText'],
                             'handle': handle if handle.startswith('@') else None})
    return sorted(channels, key=lambda channel: channel['name'].casefold())


def subscribed_artists() -> list[dict]:
    """
    Return YouTube Music's subscribed artists, most recently subscribed first.

    Many have another channel ID here than in `subscribed_channels()`; use
    `subscribed_channel_of_artist()` to match them.
    """
    artists = []
    for page in browse_pages('FEmusic_library_corpus_artists'):
        for item in find_renderers(page, 'musicResponsiveListItemRenderer'):
            artists.append({
                'channel_id': item.get('navigationEndpoint', {}).get('browseEndpoint', {}).get('browseId'),
                'name': ''.join(run['text'] for run in column_runs(item, 0))})
    return artists


def subscribed_channel_of_artist(artist_channel_id: str) -> Optional[str]:
    """
    Return the ID of the channel that an artist page's Subscribe button acts
    on, or None if the page has no such button.
    """
    page = request('browse', {'browseId': artist_channel_id})
    return next((button['channelId'] for button in find_renderers(page, 'subscribeButtonRenderer')
                 if button.get('channelId')), None)


def video_state(video_id: str) -> dict:
    """
    Return a video's like status ('LIKE', 'INDIFFERENT', 'DISLIKE' or None)
    and playability ('OK', 'UNPLAYABLE', ... or None).
    """
    return {'like_status': next(find_renderers(request('next', {'videoId': video_id}), 'likeStatus'), None),
            'playability': request('player', {'videoId': video_id}).get('playabilityStatus', {}).get('status')}


def like_song(video_id: str) -> bool:
    """
    Like a video or song. Returns False, changing nothing, if it is already
    liked (liking it again could change its place in Liked songs).
    """
    status = next(find_renderers(request('next', {'videoId': video_id}), 'likeStatus'), None)
    if status == 'LIKE':
        return False
    if status is None:
        raise YouTubeMusicError(f"Could not read {video_id}'s like status, so did not like it")
    if 'actions' not in request('like/like', {'target': {'videoId': video_id}}):
        raise YouTubeMusicError(f'Unexpected response to liking {video_id}')
    return True


def playlist_entries(playlist_id: str) -> list[dict]:
    """
    Return the entries of a public or unlisted playlist, in order.

    `entry_id` is the ID that playlist edits need (called setVideoId there).
    This reads the official API, so it needs `youtube_data_api.account`.
    YouTube Music's own view isn't used because it swaps videos for their song
    versions, which have other video IDs, and hides some entries.
    """
    entries = []
    for item in youtube_data_api.playlist_items(playlist_id):
        # An item's ID is base64 of '<playlist ID>.<entry ID>'
        decoded = base64.b64decode(item['id'] + '=' * (-len(item['id']) % 4)).decode()
        item_playlist_id, _, entry_id = decoded.partition('.')
        if item_playlist_id != playlist_id or not entry_id:
            raise YouTubeMusicError('Playlist item IDs no longer contain the entry ID')
        entries.append({'entry_id': entry_id,
                        'video_id': item['contentDetails']['videoId'],
                        'title': item['snippet']['title']})
    return entries


def add_to_playlist(playlist_id: str,
                    video_id: str,
                    before_video_id: Optional[str] = None) -> int:
    """
    Add a video to a playlist you own, then check that nothing else in the
    playlist changed. YouTube sets the entry's "Date added" to now.

    Parameters
    ----------
    playlist_id : str
        A public or unlisted playlist (PL...).
    video_id : str
        The video to add. Must not be in the playlist yet.
    before_video_id : str or None
        Put the new entry directly before this video, which must be in the
        playlist exactly once. None leaves it wherever YouTube adds it.

    Returns
    -------
    int
        The new entry's position, counting from 0.
    """
    before = playlist_entries(playlist_id)
    video_ids = [entry['video_id'] for entry in before]
    if video_id in video_ids:
        raise YouTubeMusicError(f'{video_id} is already at position {video_ids.index(video_id)}')
    if before_video_id is not None and video_ids.count(before_video_id) != 1:
        raise YouTubeMusicError(f'{before_video_id} is in the playlist'
                                f' {video_ids.count(before_video_id)} times, not once')

    def edit(action: dict) -> dict:
        response = request('browse/edit_playlist', {'playlistId': playlist_id, 'actions': [action]})
        if response.get('status') != 'STATUS_SUCCEEDED':
            raise YouTubeMusicError(f"{action['action']} failed: {response.get('status')}."
                                    ' Check the playlist before trying again')
        return response

    response = edit({'action': 'ACTION_ADD_VIDEO', 'addedVideoId': video_id})
    new_entry_id = next(find_renderers(response, 'setVideoId'))
    if before_video_id is not None:
        successor = before[video_ids.index(before_video_id)]['entry_id']
        time.sleep(2)
        edit({'action': 'ACTION_MOVE_VIDEO_BEFORE', 'setVideoId': new_entry_id,
              'movedSetVideoIdSuccessor': successor})

    # The official API can take a few seconds to show an edit
    old_ids = [entry['entry_id'] for entry in before]
    for _ in range(6):
        time.sleep(4)
        new_ids = [entry['entry_id'] for entry in playlist_entries(playlist_id)]
        if new_entry_id not in new_ids:
            continue
        position = new_ids.index(new_entry_id)
        in_place = before_video_id is None or new_ids[position + 1:position + 2] == [successor]
        if in_place and new_ids[:position] + new_ids[position + 1:] == old_ids:
            return position
    raise YouTubeMusicError('YouTube accepted the edit, but the playlist does not look as'
                            ' expected afterwards. Check it before trying again')


def main() -> None:
    parser = argparse.ArgumentParser(
        description='Signed-in YouTube and YouTube Music tasks. Prints JSON.')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('liked-songs', help='List Liked songs')
    commands.add_parser('subscribed-channels', help='List every subscribed channel')
    commands.add_parser('subscribed-artists', help='List subscribed music artists')
    artist_parser = commands.add_parser(
        'artist-channel', help="Show the channel an artist's subscription is attached to")
    artist_parser.add_argument('artist_channel_id')
    state_parser = commands.add_parser('video-state', help='Show like status and playability')
    state_parser.add_argument('video_id')
    entries_parser = commands.add_parser(
        'playlist-entries', help='List a playlist with its entry IDs (needs YOUTUBE_ACCOUNT)')
    entries_parser.add_argument('playlist_id')
    add_parser = commands.add_parser(
        'add-to-playlist', help='CHANGES THE ACCOUNT: add a video (needs YOUTUBE_ACCOUNT)')
    add_parser.add_argument('playlist_id')
    add_parser.add_argument('video_id')
    add_parser.add_argument('--before', metavar='VIDEO_ID', help='Put it directly before this video')
    like_parser = commands.add_parser('like', help='CHANGES THE ACCOUNT: like a video')
    like_parser.add_argument('video_id')
    arguments = parser.parse_args()

    try:
        if arguments.command == 'liked-songs':
            result = liked_songs()
        elif arguments.command == 'subscribed-channels':
            result = subscribed_channels()
        elif arguments.command == 'subscribed-artists':
            result = subscribed_artists()
        elif arguments.command == 'artist-channel':
            result = subscribed_channel_of_artist(arguments.artist_channel_id)
        elif arguments.command == 'video-state':
            result = video_state(arguments.video_id)
        elif arguments.command == 'playlist-entries':
            result = playlist_entries(arguments.playlist_id)
        elif arguments.command == 'add-to-playlist':
            result = {'position': add_to_playlist(arguments.playlist_id, arguments.video_id,
                                                  before_video_id=arguments.before)}
        elif arguments.command == 'like':
            result = {'newly_liked': like_song(arguments.video_id)}
    except (YouTubeMusicError, youtube_data_api.YouTubeApiError) as error:
        sys.exit(f'ERROR: {error}')
    json.dump(result, sys.stdout, indent=2, ensure_ascii=False)
    print()


if __name__ == '__main__':
    main()

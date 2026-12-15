#!/usr/bin/env python3
"""
Call the YouTube Data API v3 without ever handling the API key yourself.

Keys are stored per Google account, one variable per account, named
`YOUTUBE_API_KEY_` plus the account's email address with '@' written as '_at_'
and every other character that is not a letter, digit or underscore written as
'_'. For example the key for jasper.s.phelps@gmail.com is
`YOUTUBE_API_KEY_jasper_s_phelps_at_gmail_com`. Keys are read only from the
environment (wherever it was set), and are never printed, returned, or
included in error messages.

Every consumer must choose whose key to use, in one of these ways (the first
one given wins):
- the `--account` command-line option,
- setting `youtube_data_api.account` in Python,
- the `YOUTUBE_ACCOUNT` environment variable.

Use as a module:

    import sys, os
    sys.path.insert(0, os.path.expanduser('~/.claude/skills/youtube-apis'))
    import youtube_data_api
    youtube_data_api.account = 'jasper.s.phelps@gmail.com'
    channel = youtube_data_api.get_channel(handle='@SomeHandle')

or from the command line (prints JSON; run with --help for help):

    python3 ~/.claude/skills/youtube-apis/youtube_data_api.py \\
        --account jasper.s.phelps@gmail.com uploads UC...

Only the Python standard library is used.
"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Iterator, Optional

API_ROOT = 'https://www.googleapis.com/youtube/v3/'
ACCOUNT_VARIABLE = 'YOUTUBE_ACCOUNT'

# The Google account (email address) whose API key is used. Set this in Python,
# or set the YOUTUBE_ACCOUNT environment variable.
account = os.environ.get(ACCOUNT_VARIABLE) or None


class YouTubeApiError(Exception):
    """
    An error response from the API, or a missing key. Never contains the key.
    """


def key_variable_name(account_email: str) -> str:
    """
    Return the name of the variable holding an account's key, for example
    'YOUTUBE_API_KEY_jasper_s_phelps_at_gmail_com'.
    """
    return 'YOUTUBE_API_KEY_' + re.sub(r'\W', '_',
                                       account_email.replace('@', '_at_'))


def load_api_key() -> str:
    """
    Return the API key of `account` from the environment.

    For internal use: never print or return the key to a caller who would
    display it.
    """
    if not account:
        raise YouTubeApiError(
            'No account chosen. Pass --account <email>, set'
            ' youtube_data_api.account, or set the YOUTUBE_ACCOUNT environment'
            ' variable to the Google account whose API key should be used.')
    variable = key_variable_name(account)
    key = os.environ.get(variable, '').strip()
    if key:
        return key
    raise YouTubeApiError(
        f'No YouTube Data API key found for {account}: the environment'
        f' variable {variable} is not set. If it was just added to a shell'
        f' startup file, restart the shell (or the program) that runs this.')


def request(resource: str, **parameters) -> dict:
    """
    Make one GET request to an API resource and return the parsed response.

    Parameters
    ----------
    resource : str
        The resource path after /youtube/v3/, such as 'videos' or 'search'.
    **parameters
        Query parameters, such as part='snippet', id='abc'. Lists are joined
        with commas. Parameters whose value is None are left out.

    Returns
    -------
    dict
        The response body.
    """
    query = {}
    for name, value in parameters.items():
        if value is None:
            continue
        if isinstance(value, (list, tuple)):
            value = ','.join(str(item) for item in value)
        query[name] = value
    query['key'] = load_api_key()
    url = API_ROOT + resource + '?' + urllib.parse.urlencode(query)
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        # Only the status and Google's error body are reported, never the URL,
        # because the URL contains the key.
        try:
            body = json.load(error)['error']
            reasons = ', '.join(detail.get('reason', '')
                                for detail in body.get('errors', []))
            details = [detail.get('reason') for detail in body.get('details', [])
                       if detail.get('reason')]
            if details:
                reasons += ' (' + ', '.join(details) + ')'
            message = f"HTTP {error.code} {reasons}: {body.get('message')}"
        except Exception:
            message = f'HTTP {error.code} {error.reason}'
        raise YouTubeApiError(f'{resource}: {message}') from None
    except urllib.error.URLError as error:
        raise YouTubeApiError(f'{resource}: network error: {error.reason}') from None


def paged_items(resource: str,
                max_items: Optional[int] = None,
                **parameters) -> Iterator[dict]:
    """
    Yield the `items` of a list request, following `nextPageToken` across pages.

    Parameters
    ----------
    resource : str
        The resource path, such as 'playlistItems'.
    max_items : int or None
        Stop after this many items. None means all pages, which for 'search'
        costs 100 quota units a page.
    **parameters
        Query parameters, as for `request()`. `maxResults` defaults to 50.
    """
    parameters.setdefault('maxResults', 50)
    count = 0
    page_token = None
    while True:
        response = request(resource, pageToken=page_token, **parameters)
        for item in response.get('items', []):
            yield item
            count += 1
            if max_items is not None and count >= max_items:
                return
        page_token = response.get('nextPageToken')
        if not page_token:
            return


def get_channel(channel_id: Optional[str] = None,
                handle: Optional[str] = None,
                parts: str = 'snippet,contentDetails,statistics') -> dict:
    """
    Return one channel resource, looked up by ID (UC...) or handle (@name).
    """
    if bool(channel_id) == bool(handle):
        raise ValueError('Give exactly one of channel_id or handle')
    response = request('channels', part=parts, id=channel_id, forHandle=handle)
    items = response.get('items', [])
    if not items:
        raise YouTubeApiError(f'No channel found for {channel_id or handle}')
    return items[0]


def search(query: Optional[str] = None,
           kind: str = 'video',
           channel_id: Optional[str] = None,
           published_after: Optional[str] = None,
           published_before: Optional[str] = None,
           order: Optional[str] = None,
           max_items: int = 50,
           **parameters) -> list:
    """
    Search YouTube. Costs 100 quota units for each page of up to 50 results.

    Parameters
    ----------
    query : str or None
        The search terms. May be None when `channel_id` is given, to list a
        channel's videos by date or other `order`.
    kind : 'video', 'channel' or 'playlist'
        What to search for.
    channel_id : str or None
        Only return results from this channel.
    published_after, published_before : str or None
        RFC 3339 times, such as '2020-05-01T00:00:00Z'.
    order : str or None
        'relevance' (the API's default), 'date', 'viewCount', 'rating' or
        'title'.
    max_items : int
        The most results to return.
    **parameters
        Any other search.list parameters.

    Returns
    -------
    list of dict
        Search results; the video ID of a video result is `['id']['videoId']`.
    """
    return list(paged_items('search', max_items=max_items, part='snippet',
                            q=query, type=kind, channelId=channel_id,
                            publishedAfter=published_after,
                            publishedBefore=published_before, order=order,
                            **parameters))


def playlist_items(playlist_id: str, max_items: Optional[int] = None) -> list:
    """
    Return every item of a public playlist (1 quota unit per 50 items).

    Each item's video ID is `['contentDetails']['videoId']`; its title,
    description and position are under `['snippet']`. Private playlists such
    as Liked videos (LL) and Watch later (WL) fail with an API key.
    """
    return list(paged_items('playlistItems', max_items=max_items,
                            part='snippet,contentDetails',
                            playlistId=playlist_id))


def channel_uploads(channel_id: Optional[str] = None,
                    handle: Optional[str] = None,
                    max_items: Optional[int] = None) -> list:
    """
    Return every public upload of a channel, newest first, as playlist items.

    Much cheaper than `search()`: 1 quota unit per 50 videos. Each item's
    `['contentDetails']['videoPublishedAt']` is when the video was published.
    """
    channel = get_channel(channel_id=channel_id, handle=handle,
                          parts='contentDetails')
    uploads_id = channel['contentDetails']['relatedPlaylists']['uploads']
    return playlist_items(uploads_id, max_items=max_items)


def get_videos(video_ids: list,
               parts: str = 'snippet,contentDetails,statistics') -> list:
    """
    Return video resources for any number of video IDs (1 quota unit per 50).

    Unavailable videos (deleted or private) are silently missing from the
    result.
    """
    videos = []
    for start in range(0, len(video_ids), 50):
        response = request('videos', part=parts, id=video_ids[start:start + 50])
        videos.extend(response.get('items', []))
    return videos


def comment_threads(video_id: str, max_items: Optional[int] = None) -> list:
    """
    Return the top-level comment threads of a video (1 quota unit per 100).
    """
    return list(paged_items('commentThreads', max_items=max_items,
                            part='snippet,replies', videoId=video_id,
                            maxResults=100, textFormat='plainText'))


def check_key() -> str:
    """
    Make a cheap request to test the key, and return a short status message
    that includes only the key's last 4 characters.
    """
    suffix = load_api_key()[-4:]
    try:
        request('videos', part='id', id='dQw4w9WgXcQ')
    except YouTubeApiError as error:
        return f'Key of {account} ending in ...{suffix} FAILED: {error}'
    return f'Key of {account} ending in ...{suffix} works.'


def main() -> None:
    global account
    parser = argparse.ArgumentParser(
        description=('Call the YouTube Data API v3 using the key of the'
                     ' chosen account, from the environment. Prints JSON.'))
    parser.add_argument(
        '--account',
        help=('Email address of the Google account whose API key to use'
              f' (default: ${ACCOUNT_VARIABLE})'))
    commands = parser.add_subparsers(dest='command', required=True)

    commands.add_parser('check-key', help='Test that the key works')

    channel_parser = commands.add_parser(
        'channel', help='Show a channel, by UC... ID or @handle')
    channel_parser.add_argument('channel', help='UC... ID or @handle')

    uploads_parser = commands.add_parser(
        'uploads', help="List a channel's uploads (cheap: 1 unit per 50)")
    uploads_parser.add_argument('channel', help='UC... ID or @handle')
    uploads_parser.add_argument('--max-items', type=int)

    playlist_parser = commands.add_parser(
        'playlist', help="List a public playlist's items")
    playlist_parser.add_argument('playlist_id')
    playlist_parser.add_argument('--max-items', type=int)

    videos_parser = commands.add_parser('videos', help='Show videos by ID')
    videos_parser.add_argument('video_ids', nargs='+')

    comments_parser = commands.add_parser(
        'comments', help="List a video's comment threads")
    comments_parser.add_argument('video_id')
    comments_parser.add_argument('--max-items', type=int)

    search_parser = commands.add_parser(
        'search', help='Search (expensive: 100 units per 50 results)')
    search_parser.add_argument('query', nargs='?')
    search_parser.add_argument('--kind', default='video',
                               choices=['video', 'channel', 'playlist'])
    search_parser.add_argument('--channel-id')
    search_parser.add_argument('--published-after',
                               help='RFC 3339, e.g. 2020-05-01T00:00:00Z')
    search_parser.add_argument('--published-before')
    search_parser.add_argument(
        '--order', choices=['relevance', 'date', 'viewCount', 'rating', 'title'])
    search_parser.add_argument('--max-items', type=int, default=50)

    request_parser = commands.add_parser(
        'request',
        help='Any endpoint: request <resource> name=value ...'
             ' (e.g. request videos part=snippet id=abc)')
    request_parser.add_argument('resource')
    request_parser.add_argument('parameters', nargs='*', metavar='name=value')
    request_parser.add_argument(
        '--all-pages', action='store_true',
        help='Follow nextPageToken and print all items as one list')

    arguments = parser.parse_args()
    if arguments.account:
        account = arguments.account

    def channel_arguments(channel: str) -> dict:
        if channel.startswith('@'):
            return {'handle': channel}
        return {'channel_id': channel}

    try:
        if arguments.command == 'check-key':
            print(check_key())
            return
        if arguments.command == 'channel':
            result = get_channel(**channel_arguments(arguments.channel))
        elif arguments.command == 'uploads':
            result = channel_uploads(max_items=arguments.max_items,
                                     **channel_arguments(arguments.channel))
        elif arguments.command == 'playlist':
            result = playlist_items(arguments.playlist_id,
                                    max_items=arguments.max_items)
        elif arguments.command == 'videos':
            result = get_videos(arguments.video_ids)
        elif arguments.command == 'comments':
            result = comment_threads(arguments.video_id,
                                     max_items=arguments.max_items)
        elif arguments.command == 'search':
            result = search(arguments.query, kind=arguments.kind,
                            channel_id=arguments.channel_id,
                            published_after=arguments.published_after,
                            published_before=arguments.published_before,
                            order=arguments.order,
                            max_items=arguments.max_items)
        elif arguments.command == 'request':
            parameters = dict(parameter.split('=', 1)
                              for parameter in arguments.parameters)
            if arguments.all_pages:
                result = list(paged_items(arguments.resource, **parameters))
            else:
                result = request(arguments.resource, **parameters)
    except YouTubeApiError as error:
        sys.exit(f'ERROR: {error}')
    json.dump(result, sys.stdout, indent=2, ensure_ascii=False)
    print()


if __name__ == '__main__':
    main()
